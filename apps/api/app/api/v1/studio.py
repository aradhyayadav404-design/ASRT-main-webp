"""Private editorial history, aggregate operations and bounded membership search."""
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.v1.cms import _record_page_version
from app.core.access_policy import evaluate_access_context, get_discord_membership_verification, is_steam_identity_verified
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import require_roles
from app.models.cms import BrandSettings, NavigationItem, SitePage, StudioRevision
from app.models.content import NewsArticle
from app.models.drivers import DriverProfile, DriverSimulatorProfile
from app.models.email_system import EmailSenderConfig
from app.models.integrations import DiscordIntegrationState
from app.models.marketplace import RetailerIntegration
from app.models.racing import EventEntry, RacingEvent, SEATED_ENTRY_STATUSES, racing_time_utc
from app.models.users import AdminAuditLog, ApiServiceToken, User
from app.services.editorial import active_member_count, media_url, store_revision

router = APIRouter(prefix="/admin/studio", tags=["Owner Studio"])
owner_only = Depends(require_roles("owner"))


@router.get("/overview")
async def overview(db: AsyncSession = Depends(get_db), owner: User = owner_only):
    now = datetime.now(timezone.utc)
    cfg = get_settings()
    status = await db.scalar(select(DiscordIntegrationState))
    sims = await db.execute(
        select(DriverSimulatorProfile.simulator, func.count(DriverSimulatorProfile.id))
        .join(DriverProfile).join(User, DriverProfile.user_id == User.id)
        .where(DriverSimulatorProfile.ownership_detected.is_(True), User.is_active.is_(True),
               DriverProfile.steam_import_source != "simulated_local_test")
        .group_by(DriverSimulatorProfile.simulator)
    )
    articles = await db.scalars(select(NewsArticle).where(NewsArticle.status == "published")
                               .order_by(NewsArticle.published_at.desc()).limit(4))
    feeds = await db.execute(select(RetailerIntegration.last_sync_status, func.count())
                             .where(RetailerIntegration.is_enabled.is_(True))
                             .group_by(RetailerIntegration.last_sync_status))
    senders = await db.scalars(select(EmailSenderConfig))
    return {
        "registered": await db.scalar(select(func.count()).select_from(User).where(User.role == "driver")),
        "verified": await active_member_count(db),
        "events": await db.scalar(select(func.count()).select_from(RacingEvent).where(RacingEvent.active_at(now))),
        "entries": await db.scalar(select(func.count()).select_from(EventEntry).join(RacingEvent)
                                   .where(RacingEvent.active_at(now), EventEntry.status.in_(SEATED_ENTRY_STATUSES))),
        "simulators": dict(sims.all()),
        "news": [{"title": article.title, "slug": article.slug} for article in articles],
        "feeds": dict(feeds.all()),
        "email": {s.sender_key: s.last_test_status if s.is_active else "inactive" for s in senders},
        "database": "SQLite" if cfg.is_sqlite else "PostgreSQL",
        "steam_library": bool(cfg.steam_web_api_key.strip()),
        "discord_oauth": bool(cfg.discord_client_id and cfg.discord_client_secret),
        "discord_status": status.status if status else "unconfigured",
        "discord_last_sync": racing_time_utc(status.last_sync_at) if status else None,
        "arc_last_use": racing_time_utc(await db.scalar(select(func.max(ApiServiceToken.last_used_at))
                                         .where(ApiServiceToken.service_type == "arc_bot"))),
    }


@router.get("/members")
async def members(q: str = Query("", max_length=120), offset: int = Query(0, ge=0),
                  db: AsyncSession = Depends(get_db), owner: User = owner_only):
    query = (select(User, DriverProfile).outerjoin(DriverProfile, DriverProfile.user_id == User.id)
             .where(User.role == "driver"))
    if q.strip():
        query = query.where(or_(*(col.icontains(q.strip(), autoescape=True) for col in
                                  (User.display_name, DriverProfile.racing_name, DriverProfile.slug))))
    rows = (await db.execute(query.order_by(User.created_at.desc(), User.id).offset(offset).limit(26))).all()
    ttl = get_settings().discord_membership_verification_ttl_hours
    items = []
    for user, driver in rows[:25]:
        ctx = evaluate_access_context(user, driver, allow_staff_preview=False)
        verification = get_discord_membership_verification(driver, ttl) if driver else None
        items.append({
            "id": user.id, "name": driver.racing_name if driver else user.display_name,
            "is_active": user.is_active, "created_at": racing_time_utc(user.created_at),
            "steam": bool(driver and is_steam_identity_verified(driver)),
            "discord": verification.status if verification else "not_connected",
            "expires": verification.expires_at if verification else None,
            "access": ctx.state if user.is_active else "suspended",
        })
    return {"items": items, "more": len(rows) > 25}


RESOURCE = r"^(site|(?:news|partners|sponsors|collaborators|racing)-[a-z0-9-]{1,50})$"


@router.get("/history")
async def history(resource: str = Query(pattern=RESOURCE), db: AsyncSession = Depends(get_db),
                  owner: User = owner_only):
    records = await db.scalars(select(StudioRevision).where(StudioRevision.resource == resource)
                               .order_by(StudioRevision.created_at.desc()).limit(12))
    return [{"id": r.id, "stage": r.stage, "saved_at": racing_time_utc(r.created_at), "content": r.content}
            for r in records]


@router.post("/draft")
async def save_draft(content: dict[str, Any], resource: str = Query(pattern=RESOURCE),
                     db: AsyncSession = Depends(get_db), owner: User = owner_only):
    store_revision(db, owner, resource, content, "draft")
    db.add(AdminAuditLog(actor_user_id=owner.id, action="studio.draft.save",
                         resource_type="studio_revision", resource_id=resource))
    await db.commit()
    return {"status": "draft"}


class HeaderLink(BaseModel):
    label: str = Field(min_length=1, max_length=32)
    is_visible: bool
    sort_order: int = Field(ge=0, le=1000)


class SiteCopy(BaseModel):
    text_fields: dict[str, str] = Field(alias="copy")
    visible: dict[str, bool]
    navigation: dict[str, HeaderLink]
    tagline: str = Field(max_length=255)
    copyright_text: str = Field(max_length=255)
    logo_url: str = Field(max_length=512)
    email: EmailStr | None = None


FIELDS = {
    "hero": {"headline", "subheadline", "explore_label", "race_label", "division_label", "invite_label"},
    "asrt_intro": {"heading", "lead", "mission", "vision"},
    "sim_shepherds": {"description", "team_visual_url", "activities", "eligibility", "divisions"},
    "community_invitation": {"heading", "description"},
}
for key in ("drivers", "network", "team", "racing", "shop", "acc", "lmu", "iracing", "ac"):
    FIELDS["asrt_intro"].update({key + "_image", key + "_summary", key + "_label"})
FLAGS = {*FIELDS, "latest_news", "racing_highlights", "pit_stop_preview", "member_count", "sim_cards", "destinations"}


async def load_site(db, lock=False):
    stmt = select(SitePage).where(SitePage.slug == "home").options(selectinload(SitePage.sections))
    page = await db.scalar(stmt.with_for_update() if lock else stmt)
    brand = await db.scalar(select(BrandSettings).where(BrandSettings.singleton_key == "primary"))
    if page is None or brand is None:
        raise HTTPException(404, "Homepage is unavailable.")
    nav = (await db.scalars(select(NavigationItem).where(NavigationItem.location == "header")
                            .order_by(NavigationItem.sort_order))).all()
    return page, brand, nav


def current_site(page, brand, nav):
    copy, visible = {}, {}
    for s in page.sections:
        if s.section_key in FLAGS:
            visible[s.section_key] = s.is_visible
        for field in FIELDS.get(s.section_key, ()):
            control = "community_" + field if s.section_key == "community_invitation" else field
            copy[control] = str(s.content_json.get(field) or "")
        if s.section_key == "hero":
            for key in ("member_count", "sim_cards", "destinations"):
                visible[key] = s.content_json.get(key, True)
    return {
        "copy": copy, "visible": visible,
        "navigation": {n.href: {"label": n.label, "is_visible": n.is_visible, "sort_order": n.sort_order} for n in nav},
        "tagline": brand.tagline, "copyright_text": brand.copyright_text, "logo_url": brand.logo_url,
        "email": brand.public_contact_json.get("approved_public_email") or None,
    }


@router.get("/site")
async def get_site(db: AsyncSession = Depends(get_db), owner: User = owner_only):
    return current_site(*await load_site(db))


@router.put("/site")
async def publish_site(payload: SiteCopy, db: AsyncSession = Depends(get_db), owner: User = owner_only):
    page, brand, nav = await load_site(db, lock=True)
    before = current_site(page, brand, nav)
    if payload.navigation.keys() != before["navigation"].keys():
        raise HTTPException(409, "Navigation changed. Reload this editor before publishing.")
    store_revision(db, owner, "site", before)
    for n in nav:
        link = payload.navigation[n.href]
        if not link.label.strip():
            raise HTTPException(422, "Give every navigation item a label.")
        n.label, n.sort_order, n.is_visible = link.label.strip(), link.sort_order, link.is_visible
    for s in page.sections:
        key = s.section_key
        if key in FLAGS:
            s.is_visible = payload.visible.get(key, s.is_visible)
        content = dict(s.content_json)
        for field in FIELDS.get(key, ()):
            control = "community_" + field if key == "community_invitation" else field
            if control not in payload.text_fields:
                continue
            value = payload.text_fields[control].strip()
            if len(value) > (100 if field.endswith("_label") or field == "headline" else 2500):
                raise HTTPException(422, f"Shorten the {field} field.")
            if field == "headline" and not value:
                raise HTTPException(422, "The homepage needs a headline.")
            content[field] = media_url(value) if field.endswith(("_url", "_image")) else value
        if key == "hero":
            for flag in ("member_count", "destinations", "sim_cards"):
                content[flag] = payload.visible.get(flag, True)
        s.content_json = content
    brand.copyright_text = payload.copyright_text.strip()
    brand.tagline = payload.tagline.strip()
    brand.logo_url = media_url(payload.logo_url)
    brand.public_contact_json = {**brand.public_contact_json, "approved_public_email": payload.email or ""}
    version = await _record_page_version(db, page.id, owner.id, "Published homepage, division and navigation")
    db.add(AdminAuditLog(actor_user_id=owner.id, action="studio.site.publish", resource_type="site_page",
                         resource_id=page.id, metadata_json={"version": version}))
    await db.commit()
    return {"version": version}

