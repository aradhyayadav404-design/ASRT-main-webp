"""Exercise owner review and the worker with isolated data and no retailer traffic."""
from datetime import datetime, timedelta, timezone
import json

from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker

from app.core.database import build_async_engine, get_db
from app.core.security import create_access_token
from app.main import app
from app.models import Base, RetailerOffer, RetailerIntegration, User
from app.services import marketplace
from app.services.seed import ensure_structural_seed

ADMIN = "/api/v1/admin/pit-stop"
PUBLIC = "/api/v1/public/pit-stop"

ROW = {
    "id": "seat-1",
    "title": "Fixture racing seat",
    "brand": "Fixture",
    "model": "S2",
    "category": "seat",
    "price": 5800,
    "mrp": 6000,
    "availability": "in stock",
    "url": "https://retailer.example/seat",
    "description": "Adjustable supports",
    "shipping_info": "Domestic",
}


@pytest.fixture
async def catalogue(tmp_path):
    engine = build_async_engine("sqlite+aiosqlite:///" + (tmp_path / "shop.db").as_posix())
    sessions = async_sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    async with sessions() as db:
        await ensure_structural_seed(db)
        owner = User(display_name="Catalogue owner", role="owner")
        db.add(owner)
        await db.commit()
        token = create_access_token(owner.id, "owner")

    async def isolated_session():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = isolated_session
    try:
        transport = ASGITransport(app=app)
        async with (
            AsyncClient(transport=transport, base_url="http://test", headers={"Authorization": f"Bearer {token}"}) as admin,
            AsyncClient(transport=transport, base_url="http://test") as guest,
        ):
            retailer = await admin.post(ADMIN + "/retailers", json={
                "name": "Fixture store", "affiliate_status": "approved",
            })
            assert retailer.status_code == 201
            yield sessions, admin, guest, ADMIN + "/retailers/" + retailer.json()["id"]
    finally:
        app.dependency_overrides.pop(get_db, None)
        await engine.dispose()


@pytest.mark.asyncio
async def test_review_visibility_and_manual_verification(catalogue):
    sessions, admin, guest, retailer = catalogue
    payload = {"adapter_type": "manual", "raw_content": json.dumps([ROW])}
    assert (await admin.post(retailer + "/import", json=payload)).status_code == 200
    product, = (await admin.get(ADMIN + "/products?q=fixture")).json()
    offer, = (await admin.get(ADMIN + "/offers")).json()
    listing = PUBLIC + "/products/" + product["slug"]
    redirect = PUBLIC + "/go/" + offer["id"]
    control = ADMIN + "/offers/" + offer["id"]
    assert (await guest.get(listing)).status_code == 404
    category = ADMIN + "/categories/racing_seats"
    change = {"label": "Racing seats", "note": "Test category"}
    assert (await guest.put(category, json=change)).status_code == 401
    assert (await admin.put(category, json=change)).status_code == 200
    edited = await admin.patch(ADMIN + "/products/" + product["id"], json={
        "category": "racing_seats", "is_published": True, "name": "Fixture adjustable seat",
    })
    assert edited.status_code == 200
    assert (await guest.get(listing)).status_code == 404
    assert (await admin.patch(control, json={"offer_status": "published"})).status_code == 200
    assert (await guest.get(redirect)).status_code == 302
    result, = (await guest.get(PUBLIC + "/products?q=supports&category=racing_seats")).json()["products"]
    assert result["name"] == "Fixture adjustable seat"
    assert result["category_label"] == "Racing seats"
    assert result["min_price_inr"] == 5800
    assert (await admin.put(category, json={**change, "is_enabled": False})).status_code == 200
    assert (await guest.get(PUBLIC + "/products")).json()["total"] == 0
    assert (await guest.get(PUBLIC + "/retailers")).json() == []
    assert (await guest.get(listing)).status_code == (await guest.get(redirect)).status_code == 404
    assert (await guest.get("/api/v1/public/home")).json()["verified_stats"]["pit_shop_has_current_offers"] is False
    assert (await admin.put(category, json=change)).status_code == 200

    async with sessions() as db:
        await db.execute(update(RetailerOffer).values(last_synced_at=datetime.now(timezone.utc)-timedelta(days=15)))
        await db.commit()
    stale = (await guest.get(listing)).json()["product"]
    assert stale["min_price_inr"] is None
    unavailable, = stale["offers"]
    assert unavailable["is_stale"] and unavailable["availability_status"] == "check_retailer"
    assert unavailable["price_inr"] is None and unavailable["mrp_inr"] is None and not unavailable["shipping_info"]
    assert (await guest.get(PUBLIC + "/products?min_price_inr=1")).json()["total"] == 0
    assert (await admin.patch(control, json={"price_inr": 5600})).status_code == 422
    assert (await admin.patch(control, json={"price_inr": 5600, "verified_now": True})).status_code == 200
    assert (await guest.get(listing)).json()["product"]["min_price_inr"] == 5600
    assert (await admin.patch(control, json={"offer_status": "paused"})).status_code == 200
    assert (await guest.get(redirect)).status_code == 404


@pytest.mark.asyncio
async def test_refresh_approval_failure_and_recovery(catalogue, monkeypatch):
    sessions, admin, guest, retailer = catalogue
    feed = {"adapter_type": "json_feed", "auto_refresh": True, "feed_url": "https://retailer.example/catalogue"}
    result = await admin.put(retailer + "/integration", json=feed)
    assert result.status_code == 200
    assert (await admin.put(retailer + "/integration", json={**feed, "feed_url": feed["feed_url"]+"?secret=key"})).status_code == 422
    reply = json.dumps([ROW])

    async def download(_):
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(marketplace, "download_feed", download)

    async def refresh():
        async with sessions() as db:
            await db.execute(update(RetailerIntegration).values(last_attempt_at=None))
            await db.commit()
            assert await marketplace.run_due_retailer_sync_pass(db) == 1
            assert await marketplace.run_due_retailer_sync_pass(db) == 0
            return await db.scalar(select(RetailerIntegration))

    first = await refresh()
    assert first.last_sync_status == "success"
    assert (await guest.get(PUBLIC + "/products")).json()["total"] == 0
    product, = (await admin.get(ADMIN + "/products")).json()
    offer, = (await admin.get(ADMIN + "/offers")).json()
    assert not product["is_published"] and offer["offer_status"] == "pending_review"
    assert (await admin.patch(ADMIN + "/products/" + product["id"], json={"is_published": True})).status_code == 200
    assert (await admin.patch(ADMIN + "/offers/" + offer["id"], json={"offer_status": "published"})).status_code == 200
    listing = PUBLIC + "/products/" + product["slug"]
    assert (await guest.get(listing)).json()["product"]["min_price_inr"] == 5800
    reply = OSError("private provider error")
    failed = await refresh()
    assert failed.last_sync_status == "error" and failed.last_synced_at == first.last_synced_at
    assert "private provider error" not in failed.last_sync_error
    assert (await guest.get(listing)).json()["product"]["min_price_inr"] is None
    assert (await guest.get("/api/v1/public/home")).json()["verified_stats"]["pit_shop_has_current_offers"] is False
    reply = json.dumps([{**ROW, "price": 5400}])
    assert (await refresh()).last_sync_status == "success"
    assert (await guest.get(listing)).json()["product"]["min_price_inr"] == 5400
    reply = json.dumps([{**ROW, "id": "seat-2", "model": "S3"}])
    assert (await refresh()).last_sync_status == "success"
    assert (await guest.get(listing)).json()["product"]["min_price_inr"] is None
    reply = json.dumps([{**ROW, "variant": "Special Edition"}])
    assert (await refresh()).last_sync_status == "error"
    assert (await guest.get(listing)).json()["product"]["min_price_inr"] is None


@pytest.mark.parametrize("rows", [[{**ROW,"currency":"EUR"}], [ROW, ROW], [], [{**ROW,"price":0}]])
def test_validate_import(rows):
    with pytest.raises(ValueError):
        marketplace.parse_feed_payload(adapter_type="manual", raw_content=json.dumps(rows))

