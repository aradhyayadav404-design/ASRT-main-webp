from datetime import datetime, timedelta, timezone
import json

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import select

from app.core.database import AsyncSessionLocal
from app.core.security import create_access_token
from app.main import app
from app.models.marketplace import AffiliateClickEvent, RetailerIntegration, RetailerOffer
from app.models.users import AdminAuditLog, User


async def _tokens() -> tuple[str, str]:
    async with AsyncSessionLocal() as db:
        owner = User(display_name="Pit Stop Owner", role="owner", is_active=True)
        driver = User(display_name="Regular Driver", role="driver", is_active=True)
        db.add(owner)
        db.add(driver)
        await db.commit()
        return (
            create_access_token(subject=owner.id, role="owner"),
            create_access_token(subject=driver.id, role="driver"),
        )


@pytest.mark.asyncio
async def test_pit_stop_canonical_matching_affiliate_redirects_analytics_and_admin_rbac():
    owner_tok, driver_tok = await _tokens()
    hdr_owner = {"Authorization": f"Bearer {owner_tok}"}
    hdr_driver = {"Authorization": f"Bearer {driver_tok}"}

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # 1. RBAC protection: unauthenticated -> 401, regular driver -> 403
        assert (await client.get("/api/v1/admin/pit-stop/retailers")).status_code == 401
        assert (
            await client.get("/api/v1/admin/pit-stop/retailers", headers=hdr_driver)
        ).status_code == 403

        # 2. Zero-code onboard 3 distinct Indian retailers (Retailer A approved affiliate, B approved, C non-affiliate)
        r1 = (
            await client.post(
                "/api/v1/admin/pit-stop/retailers",
                headers=hdr_owner,
                json={
                    "name": "India Sim Alpha",
                    "website_url": "https://indiasimalpha.in",
                    "affiliate_status": "approved",
                    "is_active": True,
                },
            )
        ).json()
        r2 = (
            await client.post(
                "/api/v1/admin/pit-stop/retailers",
                headers=hdr_owner,
                json={
                    "name": "India Sim Beta",
                    "website_url": "https://indiasimbeta.in",
                    "affiliate_status": "approved",
                    "is_active": True,
                },
            )
        ).json()
        r3 = (
            await client.post(
                "/api/v1/admin/pit-stop/retailers",
                headers=hdr_owner,
                json={
                    "name": "India Sim Gamma",
                    "website_url": "https://indiasimgamma.in",
                    "affiliate_status": "prospect",
                    "is_active": True,
                },
            )
        ).json()

        # 3. Store Fernet-encrypted API credentials & affiliate template -> secret NEVER returned in plaintext!
        secret_key = "super-secret-retailer-api-key-999"
        integ_res = await client.put(
            f"/api/v1/admin/pit-stop/retailers/{r1['id']}/integration",
            headers=hdr_owner,
            json={
                "adapter_type": "json_feed",
                "affiliate_url_template": "{url}?aff_id=asrt_alpha",
                "api_credentials": {"api_key": secret_key},
            },
        )
        assert integ_res.status_code == 200
        assert integ_res.json()["integration"]["has_credentials"] is True
        assert secret_key not in integ_res.text

        async with AsyncSessionLocal() as db:
            integ_row = (
                await db.execute(
                    select(RetailerIntegration).where(RetailerIntegration.retailer_id == r1["id"])
                )
            ).scalar_one()
            assert integ_row.encrypted_credentials != ""
            assert secret_key not in integ_row.encrypted_credentials

        await client.put(
            f"/api/v1/admin/pit-stop/retailers/{r2['id']}/integration",
            headers=hdr_owner,
            json={
                "adapter_type": "csv_feed",
                "affiliate_params": {"ref": "asrt_beta"},
            },
        )

        # 4. Import same MOZA R5 Bundle from all 3 retailers (JSON, CSV, XML) + distinct R9, standalone R5, SR-P vs SR-P Lite
        feed_r1 = json.dumps(
            [
                {
                    "external_product_id": "A-R5-BUNDLE",
                    "retailer_title": "MOZA R5 Direct Drive Bundle",
                    "brand": "MOZA",
                    "model": "R5",
                    "variant": "Standard Bundle",
                    "category": "bundle",
                    "price_inr": 52999,
                    "availability_status": "in_stock",
                    "retailer_product_url": "https://indiasimalpha.in/moza-r5-bundle",
                },
                {
                    "external_product_id": "A-R5-BASE-ONLY",
                    "retailer_title": "MOZA R5 Direct Drive Wheelbase",
                    "brand": "MOZA",
                    "model": "R5",
                    "variant": "Wheelbase Only",
                    "category": "wheelbase",
                    "price_inr": 31999,
                    "availability_status": "in_stock",
                    "retailer_product_url": "https://indiasimalpha.in/moza-r5-base",
                },
                {
                    "external_product_id": "A-R9-BASE",
                    "retailer_title": "MOZA R9 V2 Direct Drive Wheelbase",
                    "brand": "MOZA",
                    "model": "R9",
                    "variant": "V2",
                    "category": "wheelbase",
                    "price_inr": 44999,
                    "availability_status": "in_stock",
                    "retailer_product_url": "https://indiasimalpha.in/moza-r9-v2",
                },
                {
                    "external_product_id": "A-SRP-PEDALS",
                    "retailer_title": "MOZA SR-P Load Cell Pedals",
                    "brand": "MOZA",
                    "model": "SR-P",
                    "variant": "Load Cell",
                    "category": "pedals",
                    "price_inr": 19999,
                    "availability_status": "in_stock",
                    "retailer_product_url": "https://indiasimalpha.in/moza-srp",
                },
                {
                    "external_product_id": "A-SRPLITE-PEDALS",
                    "retailer_title": "MOZA SR-P Lite Pedals",
                    "brand": "MOZA",
                    "model": "SR-P",
                    "variant": "Lite",
                    "category": "pedals",
                    "price_inr": 10999,
                    "availability_status": "in_stock",
                    "retailer_product_url": "https://indiasimalpha.in/moza-srp-lite",
                },
            ]
        )
        imp1 = (
            await client.post(
                f"/api/v1/admin/pit-stop/retailers/{r1['id']}/import",
                headers=hdr_owner,
                json={"adapter_type": "json_feed", "raw_content": feed_r1, "auto_publish": True},
            )
        ).json()
        assert imp1["offers_created"] == 5
        assert imp1["queued_for_review"] == 0

        # Retailer B imports MOZA R5 Bundle via CSV at a LOWER INR price (49,999) + ambiguous variant
        csv_r2 = (
            "external_product_id,retailer_title,brand,model,variant,category,price_inr,availability_status,retailer_product_url\n"
            "B-R5-BUNDLE,MOZA R5 Direct Drive Bundle,MOZA,R5,Standard Bundle,bundle,49999,in_stock,https://indiasimbeta.in/moza-r5-bundle\n"
            "B-R5-AMBIG,MOZA R5 Direct Drive Bundle Special Edition,MOZA,R5,ES + Clutch Bundle,bundle,55999,in_stock,https://indiasimbeta.in/moza-r5-clutch\n"
        )
        # Dry-run preview first!
        prev_r2 = (
            await client.post(
                f"/api/v1/admin/pit-stop/retailers/{r2['id']}/preview-import",
                headers=hdr_owner,
                json={"adapter_type": "csv_feed", "raw_content": csv_r2},
            )
        ).json()
        decisions_by_id = {i["external_product_id"]: i["decision"] for i in prev_r2["items"]}
        assert decisions_by_id["B-R5-BUNDLE"] == "exact_match"
        assert decisions_by_id["B-R5-AMBIG"] == "ambiguous_review"

        imp2 = (
            await client.post(
                f"/api/v1/admin/pit-stop/retailers/{r2['id']}/import",
                headers=hdr_owner,
                json={"adapter_type": "csv_feed", "raw_content": csv_r2, "auto_publish": True},
            )
        ).json()
        assert imp2["offers_created"] == 2
        assert imp2["queued_for_review"] == 1

        # Retailer C (non-affiliate prospect) imports MOZA R5 Bundle via XML at 54,500
        xml_r3 = """<catalog>
          <product>
            <external_product_id>C-R5-BUNDLE</external_product_id>
            <retailer_title>MOZA R5 Direct Drive Bundle</retailer_title>
            <brand>MOZA</brand>
            <model>R5</model>
            <variant>Standard Bundle</variant>
            <category>bundle</category>
            <price_inr>54500</price_inr>
            <availability_status>low_stock</availability_status>
            <retailer_product_url>https://indiasimgamma.in/moza-r5-bundle</retailer_product_url>
          </product>
        </catalog>"""
        imp3 = (
            await client.post(
                f"/api/v1/admin/pit-stop/retailers/{r3['id']}/import",
                headers=hdr_owner,
                json={"adapter_type": "xml_feed", "raw_content": xml_r3, "auto_publish": True},
            )
        ).json()
        assert imp3["offers_created"] == 1

        # 5. Verify ONE canonical MOZA R5 Bundle product with 3 independent offers sorted lowest-first!
        pub_list = (
            await client.get("/api/v1/public/pit-stop/products?sort=price_asc")
        ).json()
        # 5 distinct canonical products: R5 Bundle, R5 Base Only, R9 V2, SR-P, SR-P Lite
        assert pub_list["total"] == 5
        r5_bundle = next(p for p in pub_list["products"] if p["category"] == "bundle")
        assert r5_bundle["offer_count"] == 3
        assert [o["price_inr"] for o in r5_bundle["offers"]] == [49999, 52999, 54500]
        assert r5_bundle["offers"][0]["is_affiliate_approved"] is True
        assert r5_bundle["offers"][1]["is_affiliate_approved"] is True
        assert r5_bundle["offers"][2]["is_affiliate_approved"] is False  # Prospect -> non-affiliate!
        assert pub_list["available_brands"] == ["MOZA"]
        assert pub_list["price_filter_available"] is True

        products_url = "/api/v1/public/pit-stop/products"
        filters = {
            "brand": " moZa ",
            "category": "other",
            "q": "R5",
            "min_price_inr": 54500,
            "max_price_inr": 54500,
            "sort": "availability",
        }
        filtered = await client.get(products_url, params=filters)
        assert filtered.status_code == 200, filtered.text
        results = filtered.json()
        assert results["available_brands"] == ["MOZA"]
        assert results["total"] == 1
        [matching_bundle] = results["products"]
        assert matching_bundle["id"] == r5_bundle["id"]
        assert matching_bundle["min_price_inr"] == matching_bundle["max_price_inr"] == 54500
        assert matching_bundle["offer_count"] == 1
        assert matching_bundle["best_availability"] == "low_stock"
        assert [o["retailer_id"] for o in matching_bundle["offers"]] == [r3["id"]]

        excluded_filters = (
            {"retailer": r5_bundle["offers"][1]["retailer_slug"]},
            {"brand": "Unlisted brand"},
        )
        for extra_filter in excluded_filters:
            empty = await client.get(products_url, params={**filters, **extra_filter})
            assert empty.status_code == 200
            assert empty.json()["total"] == 0
            assert empty.json()["available_brands"] == ["MOZA"]

        invalid_range = await client.get(products_url, params={"min_price_inr": 800, "max_price_inr": 700})
        assert invalid_range.status_code == 422

        # 6. Admin resolves ambiguous matching review -> creates separate canonical product
        revs = (
            await client.get("/api/v1/admin/pit-stop/matching-reviews", headers=hdr_owner)
        ).json()
        assert len(revs) == 1
        dec = await client.post(
            f"/api/v1/admin/pit-stop/matching-reviews/{revs[0]['id']}/decide",
            headers=hdr_owner,
            json={"decision": "created_new", "publish_offer": True},
        )
        assert dec.status_code == 200

        # 7. Re-import Retailer A with updated MOZA R5 Bundle price -> updates existing offer without duplicates!
        feed_r1_update = json.dumps(
            [
                {
                    "external_product_id": "A-R5-BUNDLE",
                    "retailer_title": "MOZA R5 Direct Drive Bundle",
                    "brand": "MOZA",
                    "model": "R5",
                    "variant": "Standard Bundle",
                    "category": "bundle",
                    "price_inr": 48999,
                    "availability_status": "in_stock",
                    "retailer_product_url": "https://indiasimalpha.in/moza-r5-bundle",
                }
            ]
        )
        imp1_upd = (
            await client.post(
                f"/api/v1/admin/pit-stop/retailers/{r1['id']}/import",
                headers=hdr_owner,
                json={"adapter_type": "json_feed", "raw_content": feed_r1_update, "auto_publish": True},
            )
        ).json()
        assert imp1_upd["offers_updated"] == 1
        assert imp1_upd["offers_created"] == 0

        # 8. Product detail view increments views & click redirect returns 302 + logs AffiliateClickEvent
        detail = (
            await client.get(f"/api/v1/public/pit-stop/products/{r5_bundle['slug']}")
        ).json()["product"]
        assert detail["min_price_inr"] == 48999
        alpha_offer = detail["offers"][0]
        gamma_offer = detail["offers"][2]

        go_aff = await client.get(
            f"/api/v1/public/pit-stop/go/{alpha_offer['id']}", follow_redirects=False
        )
        assert go_aff.status_code == 302
        assert "aff_id=asrt_alpha" in go_aff.headers["location"]

        go_std = await client.get(
            f"/api/v1/public/pit-stop/go/{gamma_offer['id']}", follow_redirects=False
        )
        assert go_std.status_code == 302
        assert go_std.headers["location"] == "https://indiasimgamma.in/moza-r5-bundle"

        # 9. Stale offer detection (>14 days)
        async with AsyncSessionLocal() as db:
            off_row = (
                await db.execute(
                    select(RetailerOffer).where(RetailerOffer.id == gamma_offer["id"])
                )
            ).scalar_one()
            off_row.last_synced_at = datetime.now(timezone.utc) - timedelta(days=20)
            await db.commit()

        stale_admin = (
            await client.get("/api/v1/admin/pit-stop/offers?stale_only=true", headers=hdr_owner)
        ).json()
        assert any(o["id"] == gamma_offer["id"] and o["is_stale"] is True for o in stale_admin)

        # 10. Commission report import & analytics strictly separate clicks vs reported conversions vs confirmed sales!
        now = datetime.now(timezone.utc)
        rep_res = await client.post(
            "/api/v1/admin/pit-stop/commission-reports",
            headers=hdr_owner,
            json={
                "retailer_id": r1["id"],
                "period_start": (now - timedelta(days=30)).isoformat(),
                "period_end": now.isoformat(),
                "reported_conversions": 3,
                "confirmed_sales": 2,
                "reported_commission_inr": 4500,
                "confirmed_paid_commission_inr": 3000,
                "source_reference": "ALPHA-INV-2026-01",
            },
        )
        assert rep_res.status_code == 201

        anl = (
            await client.get("/api/v1/admin/pit-stop/analytics", headers=hdr_owner)
        ).json()
        assert anl["totals"]["product_views"] >= 1
        assert anl["totals"]["affiliate_clicks"] == 1
        assert anl["totals"]["non_affiliate_clicks"] == 1
        assert anl["totals"]["reported_conversions"] == 3
        assert anl["totals"]["confirmed_sales"] == 2
        assert anl["totals"]["reported_commission_inr"] == 4500
        assert anl["totals"]["confirmed_paid_commission_inr"] == 3000

        # 11. Pausing Retailer C immediately hides its offers publicly WITHOUT deleting history!
        pause_res = await client.patch(
            f"/api/v1/admin/pit-stop/retailers/{r3['id']}",
            headers=hdr_owner,
            json={"is_active": False},
        )
        assert pause_res.status_code == 200

        detail_after_pause = (
            await client.get(f"/api/v1/public/pit-stop/products/{r5_bundle['slug']}")
        ).json()["product"]
        assert detail_after_pause["offer_count"] == 2
        assert (
            await client.get(f"/api/v1/public/pit-stop/go/{gamma_offer['id']}", follow_redirects=False)
        ).status_code == 404

        async with AsyncSessionLocal() as db:
            # Historical click event preserved!
            clicks = (
                await db.execute(
                    select(AffiliateClickEvent).where(AffiliateClickEvent.retailer_id == r3["id"])
                )
            ).scalars().all()
            assert len(clicks) == 1
            # Audit logs recorded!
            logs = (await db.execute(select(AdminAuditLog))).scalars().all()
            assert len(logs) >= 5
