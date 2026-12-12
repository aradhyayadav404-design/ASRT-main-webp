"""
Tests for:
1. Owner-managed Homepage Banner workflow (magic-byte + dimension validation, draft isolation
   from /public/home, crop updates, publish, replace, unpublish, and safe rollback).
2. Strict Driver Social Links validation (Instagram & YouTube allowed & normalized; TikTok rejected).
"""

import struct
import zlib

import httpx
import pytest
from sqlalchemy import delete, select

from app.core.database import AsyncSessionLocal
from app.core.security import create_access_token
from app.main import app
from app.models.cms import MediaAsset, PageSection, PageVersion, SitePage
from app.models.drivers import DriverProfile
from app.models.users import User


def _make_png(width: int, height: int) -> bytes:
    """Generates a valid minimal PNG with exact width & height (zero dependencies)."""
    def _chunk(tag: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + tag
            + data
            + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    raw = b"".join(b"\x00" + b"\x10\x12\x16" * width for _ in range(min(height, 4)))
    # For header-only dimension validation + valid PNG structure, pad rows cheaply
    if height > 4:
        raw += (b"\x00" + b"\x10\x12\x16" * width) * (height - 4)
    idat = zlib.compress(raw, level=1)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _async_client() -> httpx.AsyncClient:
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://testserver",
    )


@pytest.mark.asyncio
async def test_owner_homepage_banner_upload_crop_preview_publish_unpublish_rollback():
    async with AsyncSessionLocal() as db:
        owner = User(email="banner-owner@asrt.local", display_name="Banner Owner", role="owner", is_active=True)
        db.add(owner)
        await db.commit()
        await db.refresh(owner)
        owner_id = owner.id
        owner_hdr = {"Authorization": f"Bearer {create_access_token(subject=owner.id, role='owner')}"}

    created_asset_ids: list[str] = []
    try:
        async with _async_client() as client:
            # 1. Tiny invalid image (< 640x240) MUST be rejected with 400
            tiny_png = _make_png(120, 80)
            r_tiny = await client.post(
                "/api/v1/admin/homepage-banner/upload",
                headers=owner_hdr,
                files={"file": ("tiny.png", tiny_png, "image/png")},
            )
            assert r_tiny.status_code == 400

            # 2. Valid banner #1 uploaded as DRAFT -> MUST NOT leak or publish to /public/home
            banner1_png = _make_png(1280, 480)
            r_up1 = await client.post(
                "/api/v1/admin/homepage-banner/upload?alt_text=Banner+One",
                headers=owner_hdr,
                files={"file": ("banner1.png", banner1_png, "image/png")},
            )
            assert r_up1.status_code == 201, r_up1.text
            b1_data = r_up1.json()
            assert b1_data["draft"]["width"] == 1280
            assert b1_data["draft"]["height"] == 480
            assert b1_data["published"] is None
            created_asset_ids.append(b1_data["draft"]["asset_id"])

            home_before = (await client.get("/api/v1/public/home")).json()
            hero_before = next(s for s in home_before["page"]["sections"] if s["section_type"] == "cinematic_hero")
            assert "banner_draft" not in hero_before["content_json"]
            assert hero_before["content_json"].get("banner_published") is None
            cms_before = (await client.get("/api/v1/cms/pages/home")).json()
            public_hero = next(s for s in cms_before["sections"] if s["section_type"] == "cinematic_hero")
            assert "banner_draft" not in public_hero["content_json"]
            preview_url = "/api/v1/cms/admin/pages/home/preview"
            assert (await client.get(preview_url)).status_code == 401
            draft_preview = (await client.get(preview_url, headers=owner_hdr)).json()
            draft_hero = next(s for s in draft_preview["sections"] if s["section_type"] == "cinematic_hero")
            assert draft_hero["content_json"]["banner_draft"]["asset_id"] == b1_data["draft"]["asset_id"]

            # 3. Adjust crop focal-point & overlay opacity on DRAFT (still unpublished!)
            r_crop = await client.patch(
                "/api/v1/admin/homepage-banner/draft",
                headers=owner_hdr,
                json={"focal_x": 35, "focal_y": 65, "zoom": 1.15, "overlay_opacity": 0.6, "alt_text": "Cropped One"},
            )
            assert r_crop.status_code == 200
            assert r_crop.json()["draft"]["focal_x"] == 35
            assert r_crop.json()["draft"]["zoom"] == 1.15
            assert r_crop.json()["published"] is None

            # 4. Publish banner #1 -> public homepage now displays published banner #1
            r_pub1 = await client.post("/api/v1/admin/homepage-banner/publish", headers=owner_hdr)
            assert r_pub1.status_code == 200
            pub1_url = r_pub1.json()["published"]["image_url"]
            assert pub1_url.startswith("/api/v1/public/media/banners/")

            home_pub1 = (await client.get("/api/v1/public/home")).json()
            hero_pub1 = next(s for s in home_pub1["page"]["sections"] if s["section_type"] == "cinematic_hero")
            assert hero_pub1["content_json"]["banner_published"]["image_url"] == pub1_url
            assert hero_pub1["content_json"]["banner_published"]["focal_x"] == 35
            assert "banner_draft" not in hero_pub1["content_json"]

            # 5. Upload & publish banner #2 -> banner #1 retained as previous_published
            banner2_png = _make_png(1440, 520)
            r_up2 = await client.post(
                "/api/v1/admin/homepage-banner/upload?alt_text=Banner+Two",
                headers=owner_hdr,
                files={"file": ("banner2.png", banner2_png, "image/png")},
            )
            assert r_up2.status_code == 201
            created_asset_ids.append(r_up2.json()["draft"]["asset_id"])
            r_pub2 = await client.post("/api/v1/admin/homepage-banner/publish", headers=owner_hdr)
            assert r_pub2.status_code == 200
            assert r_pub2.json()["previous_published"]["image_url"] == pub1_url
            cms_after = (await client.get("/api/v1/cms/pages/home")).json()
            public_hero = next(s for s in cms_after["sections"] if s["section_type"] == "cinematic_hero")
            assert "banner_previous_published" not in public_hero["content_json"]

            # 6. Unpublish -> public homepage has no published banner
            r_unpub = await client.post("/api/v1/admin/homepage-banner/unpublish", headers=owner_hdr)
            assert r_unpub.status_code == 200
            assert r_unpub.json()["published"] is None
            home_unpub = (await client.get("/api/v1/public/home")).json()
            hero_unpub = next(s for s in home_unpub["page"]["sections"] if s["section_type"] == "cinematic_hero")
            assert hero_unpub["content_json"]["banner_published"] is None

            # 7. Rollback -> restores previously published banner safely!
            r_rb = await client.post("/api/v1/admin/homepage-banner/rollback", headers=owner_hdr)
            assert r_rb.status_code == 200
            assert r_rb.json()["published"] is not None
    finally:
        async with AsyncSessionLocal() as db:
            page = (await db.execute(select(SitePage).where(SitePage.slug == "home"))).scalar_one_or_none()
            if page:
                hero = (
                    await db.execute(
                        select(PageSection).where(
                            PageSection.page_id == page.id,
                            PageSection.section_type == "cinematic_hero",
                        )
                    )
                ).scalar_one_or_none()
                if hero:
                    c = dict(hero.content_json or {})
                    c.pop("banner_draft", None)
                    c.pop("banner_published", None)
                    c.pop("banner_previous_published", None)
                    c["hero_media_type"] = "telemetry"
                    c["hero_image_url"] = ""
                    c["hero_mobile_image_url"] = ""
                    hero.content_json = c
                await db.execute(
                    delete(PageVersion).where(
                        PageVersion.page_id == page.id,
                        PageVersion.created_by_user_id == owner_id,
                    )
                )
            if created_asset_ids:
                await db.execute(delete(MediaAsset).where(MediaAsset.id.in_(created_asset_ids)))
            await db.execute(delete(User).where(User.id == owner_id))
            await db.commit()


@pytest.mark.asyncio
async def test_driver_social_links_allow_instagram_youtube_and_reject_tiktok():
    async with AsyncSessionLocal() as db:
        u = User(display_name="Social Link Racer", role="driver", is_active=True)
        db.add(u)
        await db.flush()
        d = DriverProfile(
            user_id=u.id,
            slug="social-link-racer",
            racing_name="Social Link Racer",
            steam_id_64="76561198000955001",
            onboarding_status="completed",
            approval_status="approved",
        )
        db.add(d)
        await db.commit()
        await db.refresh(u)
        await db.refresh(d)
        uid, did = u.id, d.id
        hdr = {"Authorization": f"Bearer {create_access_token(subject=u.id, role='driver')}"}

    try:
        async with _async_client() as client:
            # TikTok must be rejected (400)
            r_tt = await client.patch(
                "/api/v1/driver/profile",
                headers=hdr,
                json={"social_links": {"tiktok": "https://www.tiktok.com/@racer"}},
            )
            assert r_tt.status_code == 400

            # Valid Instagram & YouTube (@handle and full URL) succeed and normalize cleanly
            r_ok = await client.patch(
                "/api/v1/driver/profile",
                headers=hdr,
                json={
                    "social_links": {
                        "instagram": "@asrt_driver",
                        "youtube": "https://www.youtube.com/@asrtracing",
                    }
                },
            )
            assert r_ok.status_code == 200, r_ok.text
            saved = r_ok.json()["social_links_json"]
            assert saved["instagram"] == "https://www.instagram.com/asrt_driver/"
            assert saved["youtube"] == "https://www.youtube.com/@asrtracing"
            assert "tiktok" not in saved
    finally:
        async with AsyncSessionLocal() as db:
            await db.execute(delete(DriverProfile).where(DriverProfile.id == did))
            await db.execute(delete(User).where(User.id == uid))
            await db.commit()
