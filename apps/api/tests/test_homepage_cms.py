from datetime import datetime, timedelta, timezone

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import delete, select

from app.core.database import AsyncSessionLocal
from app.core.middleware import rate_limiter
from app.core.security import create_access_token, hash_password
from app.main import app
from app.models.cms import PageVersion
from app.models.content import NewsArticle, PitStopDeal
from app.models.directory import Collaborator, Partner, Sponsor
from app.models.drivers import DriverProfile, DriverSimulatorProfile
from app.models.racing import RaceResult, RacingEvent
from app.models.users import User


@pytest.mark.asyncio
async def test_homepage_published_filtering_privacy_ordering_and_stale_deals():
    rate_limiter.clear()
    now = datetime.now(timezone.utc)
    stale_time = now - timedelta(days=20)

    async with AsyncSessionLocal() as db:
        # 1. Drivers: 1 private, 2 public featured (testing order, privacy, multi-sim Sim Shepherd)
        d_private = DriverProfile(
            slug="private-driver",
            racing_name="Hidden Racer",
            real_name="Secret Name",
            country_code="IN",
            show_country_publicly=True,
            is_public=False,
            is_featured=True,
            featured_order=1,
            steam_id_64="76561198000000001",
        )
        d_pub_second = DriverProfile(
            slug="pub-driver-2",
            racing_name="Racer Two",
            real_name="Should Not Leak",
            country_code="IN",
            show_country_publicly=False,  # Privacy: country must stay hidden
            is_public=True,
            is_featured=True,
            featured_order=2,
            is_sim_shepherd=False,
            steam_id_64="76561198000000002",
            steam_verified_at=now,
        )
        d_pub_first = DriverProfile(
            slug="pub-driver-1",
            racing_name="Racer One",
            real_name="Also Private",
            country_code="IN",
            show_country_publicly=True,
            is_public=True,
            is_featured=True,
            featured_order=1,
            is_sim_shepherd=True,
            sim_shepherd_role="Endurance Lead",
            approved_portrait_url="https://cdn.example.com/approved-portrait.webp",
            steam_id_64="76561198000000003",
            steam_verified_at=now,
        )
        db.add_all([d_private, d_pub_second, d_pub_first])
        await db.flush()

        # Multi-simulator membership for Sim Shepherd
        db.add_all(
            [
                DriverSimulatorProfile(
                    driver_id=d_pub_first.id,
                    simulator="acc",
                    verification_status="verified",
                    verification_source="ASRT Steward",
                ),
                DriverSimulatorProfile(
                    driver_id=d_pub_first.id,
                    simulator="lmu",
                    verification_status="self_declared",
                ),
            ]
        )

        # 2. Directories (published + unpublished + unsafe URL check)
        p_pub = Partner(
            slug="partner-pub",
            name="Approved Partner",
            tagline="Official partner",
            website_url="https://partner.example.com",
            is_featured=True,
            is_published=True,
            sort_order=1,
        )
        p_draft = Partner(
            slug="partner-draft",
            name="Unpublished Partner",
            tagline="Draft",
            is_featured=True,
            is_published=False,
            sort_order=0,
        )
        c_pub = Collaborator(
            slug="collab-pub",
            name="Approved Collaborator",
            tagline="Creator partner",
            website_url="javascript:alert(1)",  # Must be sanitized out!
            collaborator_type="creator",
            is_featured=True,
            is_published=True,
            sort_order=1,
        )
        s_pub = Sponsor(
            slug="sponsor-pub",
            name="Approved Sponsor",
            tagline="Season sponsor",
            tier="Title Sponsor",
            is_featured=True,
            is_published=True,
            sort_order=1,
        )

        # 3. Racing events (1 upcoming, 1 draft, 1 completed with P1 result)
        e_upcoming = RacingEvent(
            slug="evt-upcoming",
            title="Monza 3H Endurance",
            championship_name="ASRT GT Series",
            simulator="acc",
            track_name="Monza",
            car_class="GT3",
            status="registration_open",
            is_featured=True,
            starts_at=now + timedelta(days=7),
        )
        e_draft = RacingEvent(
            slug="evt-draft",
            title="Draft Secret Event",
            simulator="lmu",
            status="draft",
            starts_at=now + timedelta(days=3),
        )
        e_completed = RacingEvent(
            slug="evt-completed",
            title="Spa 2H Sprint",
            simulator="acc",
            track_name="Spa",
            car_class="GT3",
            status="completed",
            starts_at=now - timedelta(days=3),
            ends_at=now - timedelta(days=3),
        )
        e_unverified = RacingEvent(
            slug="evt-unverified",
            title="Unverified finish",
            simulator="acc",
            status="completed",
            starts_at=now - timedelta(days=1),
        )
        verifier = User(display_name="Result Steward", role="steward")
        db.add_all([p_pub, p_draft, c_pub, s_pub, e_upcoming, e_draft, e_completed, e_unverified, verifier])
        await db.flush()

        db.add(
            RaceResult(
                event_id=e_completed.id,
                driver_id=d_pub_first.id,
                position=1,
                laps_completed=52,
                points_awarded=25,
                status_flag="finished",
                verified_by_user_id=verifier.id,
            )
        )
        db.add(RaceResult(event_id=e_unverified.id, driver_id=d_pub_first.id, position=1))

        # 4. News (1 draft, 1 published featured)
        n_draft = NewsArticle(
            slug="news-draft-only",
            title="Secret Draft",
            excerpt="Do not publish",
            category="ASRT Announcements",
            status="draft",
            is_featured=True,
        )
        n_pub = NewsArticle(
            slug="news-published-featured",
            title="Season Launch Dispatch",
            excerpt="Official published update",
            category="ASRT Announcements",
            status="published",
            is_featured=True,
            published_at=now,
        )

        # 5. Pit Stop deals (1 fresh, 1 stale, 1 unpublished)
        deal_fresh = PitStopDeal(
            slug="deal-fresh",
            title="Direct Drive Wheelbase",
            category="wheelbase",
            brand="SimBrand",
            retailer_name="IndiaSimStore",
            price_inr=49999,
            availability_status="in_stock",
            product_url="https://store.example.com/dd",
            source_type="manual_approved",
            last_checked_at=now - timedelta(days=1),
            is_featured=True,
            is_published=True,
        )
        deal_stale = PitStopDeal(
            slug="deal-stale",
            title="3D Printed Button Box",
            category="3d_printed",
            brand="LocalMaker",
            retailer_name="India3D",
            price_inr=3499,
            availability_status="check_retailer",
            product_url="https://store.example.com/box",
            source_type="manual_approved",
            last_checked_at=stale_time,
            is_featured=True,
            is_published=True,
        )
        deal_unpub = PitStopDeal(
            slug="deal-hidden",
            title="Hidden Unapproved Deal",
            category="pedals",
            brand="X",
            retailer_name="Y",
            price_inr=1000,
            product_url="https://store.example.com/x",
            source_type="manual_approved",
            last_checked_at=now,
            is_featured=True,
            is_published=False,
        )
        db.add_all([n_draft, n_pub, deal_fresh, deal_stale, deal_unpub])
        await db.commit()

    try:
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as client:
            res = await client.get("/api/v1/public/home")
            assert res.status_code == 200
            data = res.json()

            # Drivers: private excluded, ordered by featured_order, privacy respected
            drivers = data["featured_drivers"]
            assert [d["slug"] for d in drivers] == ["pub-driver-1", "pub-driver-2"]
            assert drivers[0]["country_code"] == "IN"
            assert drivers[0]["approved_image_url"] == "https://cdn.example.com/approved-portrait.webp"
            assert drivers[1]["country_code"] == ""  # show_country_publicly=False
            assert "real_name" not in drivers[0]
            assert "steam_id_64" not in drivers[0]

            # The filter must match the card. A self-declared simulator is private.
            assert len(data["featured_sim_shepherds"]) == 1
            acc_res = await client.get("/api/v1/public/sim-shepherds?simulator=acc")
            lmu_res = await client.get("/api/v1/public/sim-shepherds?simulator=lmu")
            assert [d["slug"] for d in acc_res.json()] == ["pub-driver-1"]
            assert lmu_res.status_code == 200
            assert lmu_res.json() == []

            # Directories: 3 independent lists, unpublished excluded, javascript: URL sanitized
            assert [p["slug"] for p in data["featured_partners"]] == ["partner-pub"]
            assert [c["slug"] for c in data["featured_collaborators"]] == ["collab-pub"]
            assert data["featured_collaborators"][0]["website_url"] is None
            assert [s["slug"] for s in data["featured_sponsors"]] == ["sponsor-pub"]

            # Racing: draft excluded, upcoming returned, verified P1 highlight returned
            assert [e["slug"] for e in data["upcoming_events"]] == ["evt-upcoming"]
            assert len(data["recent_verified_results"]) == 1
            assert data["recent_verified_results"][0]["winner_racing_name"] == "Racer One"

            # News: draft excluded, published returned
            news_slugs = [n["slug"] for n in data["latest_news"]]
            assert "news-published-featured" in news_slugs
            assert "news-draft-only" not in news_slugs

            # Pit Stop: unpublished excluded, stale detection works
            deals = {d["slug"]: d for d in data["featured_pit_stop_deals"]}
            assert set(deals.keys()) == {"deal-fresh", "deal-stale"}
            assert deals["deal-fresh"]["is_stale"] is False
            assert deals["deal-stale"]["is_stale"] is True

            # Verified stats reflect real DB counts
            assert data["verified_stats"]["published_drivers"] == 2
            assert data["verified_stats"]["published_sim_shepherds"] == 1
            assert data["verified_stats"]["published_partners"] == 1
            assert data["verified_stats"]["published_collaborators"] == 1
            assert data["verified_stats"]["published_sponsors"] == 1
    finally:
        # Clean up test fixtures so subsequent tests see a clean state
        async with AsyncSessionLocal() as db:
            await db.execute(delete(RaceResult))
            await db.execute(delete(RacingEvent))
            await db.execute(delete(User).where(User.id == verifier.id))
            await db.execute(delete(DriverSimulatorProfile))
            await db.execute(delete(DriverProfile))
            await db.execute(delete(Partner))
            await db.execute(delete(Collaborator))
            await db.execute(delete(Sponsor))
            await db.execute(delete(PitStopDeal))
            await db.execute(
                delete(NewsArticle).where(
                    NewsArticle.slug.in_(["news-draft-only", "news-published-featured"])
                )
            )
            await db.commit()


@pytest.mark.asyncio
async def test_cms_section_edit_visibility_reorder_and_preview():
    rate_limiter.clear()
    async with AsyncSessionLocal() as db:
        owner = (
            await db.execute(select(User).where(User.email == "cms-owner@asrt.local"))
        ).scalar_one_or_none()
        if owner is None:
            owner = User(
                email="cms-owner@asrt.local",
                password_hash=hash_password("CmsOwnerStrong!2026"),
                display_name="CMS Owner",
                role="owner",
                is_active=True,
            )
            db.add(owner)
            await db.commit()
        owner_id = owner.id

    owner_jwt = create_access_token(subject=owner_id, role="owner")
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Unauthenticated preview rejected
        unauth = await client.get("/api/v1/cms/admin/pages/home/preview")
        assert unauth.status_code == 401

        # Owner preview succeeds
        prev = await client.get(
            "/api/v1/cms/admin/pages/home/preview",
            headers={"Authorization": f"Bearer {owner_jwt}"},
        )
        assert prev.status_code == 200
        sections = prev.json()["sections"]
        assert len(sections) == 9
        hero = next(s for s in sections if s["section_key"] == "hero")
        news_sec = next(s for s in sections if s["section_key"] == "latest_news")
        original_hero_content = dict(hero["content_json"])
        original_order = [{"section_id": s["id"], "sort_order": s["sort_order"]} for s in sections]

        # Edit hero headline + hide latest_news
        updated_content = dict(original_hero_content, headline="CUSTOM CMS HEADLINE.")
        patch_hero = await client.patch(
            f"/api/v1/cms/admin/sections/{hero['id']}",
            headers={"Authorization": f"Bearer {owner_jwt}"},
            json={"content_json": updated_content},
        )
        assert patch_hero.status_code == 200

        hide_news = await client.patch(
            f"/api/v1/cms/admin/sections/{news_sec['id']}",
            headers={"Authorization": f"Bearer {owner_jwt}"},
            json={"is_visible": False},
        )
        assert hide_news.status_code == 200

        # Reorder first two sections
        reordered = await client.put(
            "/api/v1/cms/admin/pages/home/sections/reorder",
            headers={"Authorization": f"Bearer {owner_jwt}"},
            json={
                "items": [
                    {"section_id": sections[0]["id"], "sort_order": 2},
                    {"section_id": sections[1]["id"], "sort_order": 1},
                ]
            },
        )
        assert reordered.status_code == 200

        # Verify public home API reflects edits, visibility, and ordering
        home_after = (await client.get("/api/v1/public/home")).json()
        secs_after = home_after["page"]["sections"]
        hero_after = next(s for s in secs_after if s["section_key"] == "hero")
        news_after = next(s for s in secs_after if s["section_key"] == "latest_news")
        assert hero_after["content_json"]["headline"] == "CUSTOM CMS HEADLINE."
        assert news_after["is_visible"] is False
        assert hero_after["sort_order"] == 2

        # Restore original CMS state
        await client.patch(
            f"/api/v1/cms/admin/sections/{hero['id']}",
            headers={"Authorization": f"Bearer {owner_jwt}"},
            json={"content_json": original_hero_content},
        )
        await client.patch(
            f"/api/v1/cms/admin/sections/{news_sec['id']}",
            headers={"Authorization": f"Bearer {owner_jwt}"},
            json={"is_visible": True},
        )
        await client.put(
            "/api/v1/cms/admin/pages/home/sections/reorder",
            headers={"Authorization": f"Bearer {owner_jwt}"},
            json={"items": original_order},
        )

    # Confirm PageVersion history recorded snapshots
    async with AsyncSessionLocal() as db:
        versions = (await db.execute(select(PageVersion))).scalars().all()
        assert len(versions) >= 4
