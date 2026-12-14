"""
Complete Owner Admin Control Centre CRUD APIs:
- Independent Directories: Partners, Collaborators, Sponsors
- Racing Events & Verified Race Results
- Newsroom (Draft / Scheduled / Published / Archived)
- Contact Enquiries Management
- Media Library Upload & Listing
- CMS Page Versions & Rollback
- Staff Roles & Granular Permissions (strict Owner non-demotion / anti-lockout protection)
- ARC Service Tokens, Webhooks & System Health / Backup Status
"""

from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any, get_args

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse
from pydantic import BaseModel, EmailStr, Field, ValidationError, model_validator
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import hash_password, require_roles
from app.core.uploads import validate_banner_image_dimensions, validate_upload
from app.models.cms import MediaAsset, PageSection, PageVersion, SitePage
from app.models.content import ContactEnquiry, NewsArticle
from app.models.directory import Collaborator, Partner, Sponsor
from app.models.drivers import DriverProfile
from app.services.notifications import race_notice, remind_entrants
from app.models.integrations import WebhookEndpoint
from app.models.racing import (
    SEATED_ENTRY_STATUSES,
    EventEntry,
    RaceResult,
    RacingEvent,
    RacingEventEligibility,
    racing_time_utc,
)
from app.models.users import AdminAuditLog, ApiServiceToken, User
from app.services.editorial import media_url, store_revision
from app.services.marketplace import make_slug, safe_http_url
from app.services.racing_eligibility import lock_racing_event, racing_registration_block_reason

router = APIRouter(prefix="/admin", tags=["Owner Admin Content, Staff & System"])

SAFE_MEDIA_NAME = re.compile(r"^[a-f0-9]{32}\.(jpg|png|webp|mp4|webm)$")

ALL_STAFF_PERMISSIONS = [
    "cms:edit",
    "media:manage",
    "drivers:moderate",
    "directories:manage",
    "racing:manage",
    "news:manage",
    "pit_shop:manage",
    "email:manage",
    "enquiries:manage",
    "social:moderate",
    "integrations:manage",
]


def _audit(
    db: AsyncSession,
    *,
    actor: User,
    action: str,
    resource_type: str,
    resource_id: str | None,
    request: Request,
    metadata: dict[str, Any] | None = None,
) -> None:
    db.add(
        AdminAuditLog(
            actor_user_id=actor.id,
            action=action,
            resource_type=resource_type,
            resource_id=resource_id,
            metadata_json=metadata or {},
            ip_address=request.client.host if request.client else None,
        )
    )


# ---------------------------------------------------------------------------
# 1. Independent Directories (Partners, Collaborators, Sponsors)
# ---------------------------------------------------------------------------
class DirectoryEntityUpsertRequest(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    slug: str | None = Field(default=None, max_length=120)
    tagline: str = Field(default="", max_length=240)
    description: str = Field(default="", max_length=5000)
    products_services: str = Field(default="", max_length=3000)
    logo_url: str = Field(default="", max_length=512)
    website_url: str | None = Field(default=None, max_length=512)
    instagram_url: str | None = Field(default=None, max_length=512)
    youtube_url: str | None = Field(default=None, max_length=512)
    discord_url: str | None = Field(default=None, max_length=512)
    category_or_tier: str = Field(default="", max_length=80)
    campaign_title: str | None = Field(default=None, max_length=200)
    campaign_description: str = Field(default="", max_length=3000)
    is_featured: bool = False
    is_published: bool = False
    sort_order: int = 0


def _serialize_directory_entity(entity: Any, kind: str) -> dict[str, Any]:
    extra = (
        {"partner_category": entity.partner_category}
        if kind == "partner"
        else {"collaborator_type": entity.collaborator_type}
        if kind == "collaborator"
        else {
            "tier": entity.tier,
            "campaign_title": entity.campaign_title,
            "campaign_description": entity.campaign_description,
        }
    )
    return {
        "id": entity.id,
        "slug": entity.slug,
        "name": entity.name,
        "tagline": entity.tagline,
        "description": entity.description,
        "products_services": entity.products_services,
        "logo_url": entity.logo_url,
        "website_url": entity.website_url,
        "instagram_url": entity.instagram_url,
        "youtube_url": entity.youtube_url,
        "discord_url": entity.discord_url,
        "is_featured": entity.is_featured,
        "is_published": entity.is_published,
        "sort_order": entity.sort_order,
        **extra,
    }


def _register_directory_crud(prefix: str, model_cls: type, kind: str):
    @router.get(f"/{prefix}")
    async def _list(
        db: AsyncSession = Depends(get_db),
        _u: User = Depends(require_roles("owner", "admin", "editor")),
    ):
        rows = (
            await db.execute(select(model_cls).order_by(model_cls.sort_order.asc(), model_cls.name.asc()))
        ).scalars().all()
        return [_serialize_directory_entity(r, kind) for r in rows]

    @router.post(f"/{prefix}", status_code=status.HTTP_201_CREATED)
    async def _create(
        payload: DirectoryEntityUpsertRequest,
        request: Request,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(require_roles("owner", "admin", "editor")),
    ):
        slug = make_slug(payload.slug or payload.name)
        dup = (await db.execute(select(model_cls.id).where(model_cls.slug == slug))).scalar_one_or_none()
        if dup:
            raise HTTPException(status_code=409, detail=f"{kind.title()} slug '{slug}' already exists.")
        kwargs: dict[str, Any] = {
            "slug": slug,
            "name": payload.name.strip(),
            "tagline": payload.tagline.strip(),
            "description": payload.description.strip(),
            "products_services": payload.products_services.strip(),
            "logo_url": media_url(payload.logo_url),
            "website_url": safe_http_url(payload.website_url) or None,
            "instagram_url": safe_http_url(payload.instagram_url) or None,
            "youtube_url": safe_http_url(payload.youtube_url) or None,
            "discord_url": safe_http_url(payload.discord_url) or None,
            "is_featured": payload.is_featured,
            "is_published": payload.is_published,
            "sort_order": payload.sort_order,
        }
        if kind == "partner":
            kwargs["partner_category"] = payload.category_or_tier or "Business Partner"
        elif kind == "collaborator":
            kwargs["collaborator_type"] = payload.category_or_tier or "community"
        else:
            kwargs["tier"] = payload.category_or_tier or "Official Sponsor"
            kwargs["campaign_title"] = payload.campaign_title
            kwargs["campaign_description"] = payload.campaign_description

        obj = model_cls(**kwargs)
        db.add(obj)
        await db.flush()
        _audit(
            db,
            actor=current_user,
            action=f"admin.{kind}.create",
            resource_type=kind,
            resource_id=obj.id,
            request=request,
            metadata={"slug": obj.slug, "is_published": obj.is_published},
        )
        await db.commit()
        await db.refresh(obj)
        return _serialize_directory_entity(obj, kind)

    @router.patch(f"/{prefix}/{{item_id}}")
    async def _update(
        item_id: str,
        payload: dict[str, Any],
        request: Request,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(require_roles("owner", "admin", "editor")),
    ):
        obj = (await db.execute(select(model_cls).where(model_cls.id == item_id))).scalar_one_or_none()
        if obj is None:
            raise HTTPException(status_code=404, detail=f"{kind.title()} not found.")
        current = _serialize_directory_entity(obj, kind)
        store_revision(db, current_user, f"{prefix}-{item_id}", current)
        category = {"partner": "partner_category", "collaborator": "collaborator_type", "sponsor": "tier"}[kind]
        try:
            validated = DirectoryEntityUpsertRequest.model_validate({
                **current, "category_or_tier": payload.get(category, current[category]), **payload,
            })
        except ValidationError as exc:
            raise HTTPException(422, exc.errors()[0]["msg"]) from exc
        for k, v in validated.model_dump(exclude={"slug", "category_or_tier"}).items():
            if k not in payload or not hasattr(obj, k):
                continue
            if k == "logo_url":
                v = media_url(v)
            elif k.endswith("_url") and v and not safe_http_url(v):
                raise HTTPException(422, "External links must be valid HTTP or HTTPS URLs.")
            setattr(obj, k, v)
        setattr(obj, category, validated.category_or_tier)
        _audit(
            db,
            actor=current_user,
            action=f"admin.{kind}.update",
            resource_type=kind,
            resource_id=obj.id,
            request=request,
            metadata={"fields": list(payload.keys())},
        )
        await db.commit()
        await db.refresh(obj)
        return _serialize_directory_entity(obj, kind)

    @router.delete(f"/{prefix}/{{item_id}}")
    async def _delete(
        item_id: str,
        request: Request,
        db: AsyncSession = Depends(get_db),
        current_user: User = Depends(require_roles("owner", "admin")),
    ):
        obj = (await db.execute(select(model_cls).where(model_cls.id == item_id))).scalar_one_or_none()
        if obj is None:
            raise HTTPException(status_code=404, detail=f"{kind.title()} not found.")
        await db.delete(obj)
        _audit(
            db,
            actor=current_user,
            action=f"admin.{kind}.delete",
            resource_type=kind,
            resource_id=item_id,
            request=request,
        )
        await db.commit()
        return {"status": "deleted", "id": item_id}


_register_directory_crud("partners", Partner, "partner")
_register_directory_crud("collaborators", Collaborator, "collaborator")
_register_directory_crud("sponsors", Sponsor, "sponsor")


# ---------------------------------------------------------------------------
# 2. Racing Events & Verified Results
# ---------------------------------------------------------------------------
EVENT_TIMING_FIELDS = ("registration_opens_at", "registration_closes_at", "starts_at", "ends_at")


class RacingEventScheduleRequest(BaseModel):
    status: str = Field(
        default="draft",
        pattern=r"^(draft|scheduled|upcoming|registration_open|live|completed|cancelled)$",
    )
    registration_opens_at: datetime | None = None
    registration_closes_at: datetime | None = None
    starts_at: datetime | None = None
    ends_at: datetime | None = None

    @model_validator(mode="after")
    def validate_schedule(self):
        opens_at = self.registration_opens_at
        closes_at = self.registration_closes_at
        starts_at = self.starts_at
        ends_at = self.ends_at
        if self.status == "scheduled":
            if opens_at is None or closes_at is None or starts_at is None or ends_at is None or any(
                value.utcoffset() is None for value in (opens_at, closes_at, starts_at, ends_at)
            ):
                raise ValueError("Set registration open, registration close, race start, and race end with time zones.")
            if not opens_at < closes_at <= starts_at < ends_at:
                raise ValueError("Registration must open before it closes, close by race start, and the race must end after it starts.")

        for field in EVENT_TIMING_FIELDS:
            setattr(self, field, racing_time_utc(getattr(self, field)))
        return self


class RacingEventUpsertRequest(RacingEventScheduleRequest):
    title: str = Field(min_length=3, max_length=200)
    slug: str | None = Field(default=None, max_length=140)
    championship_name: str | None = Field(default=None, max_length=160)
    simulator: str = Field(pattern=r"^(acc|lmu|iracing|ac|multi)$")
    track_name: str = Field(default="", max_length=160)
    car_class: str = Field(default="", max_length=120)
    eligibility: RacingEventEligibility = "driver"
    max_entries: int | None = Field(default=None, ge=1, le=500)
    briefing_markdown: str = Field(default="", max_length=20_000)
    is_featured: bool = False


class RaceResultCreateRequest(BaseModel):
    driver_id: str | None = None
    entry_id: str | None = None
    position: int = Field(ge=1, le=500)
    laps_completed: int = Field(default=0, ge=0)
    points_awarded: int = Field(default=0, ge=0)
    status_flag: str = Field(default="finished", pattern=r"^(finished|dnf|dsq|dns)$")


class RacingEventEntryOut(BaseModel):
    id: str
    racing_name: str
    status: str
    car_number: str | None
    car_model: str | None
    team_name: str | None
    created_at: datetime


async def _lock_admin_race(db: AsyncSession, event_id: str) -> RacingEvent:
    event = await lock_racing_event(db, event_id)
    if event is None:
        raise HTTPException(status_code=404, detail="Racing event not found.")
    return event


@router.get("/racing/events")
async def admin_list_racing_events(
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(require_roles("owner", "admin", "steward")),
):
    rows = (
        await db.execute(
            select(RacingEvent)
            .options(selectinload(RacingEvent.entries), selectinload(RacingEvent.results))
            .order_by(RacingEvent.created_at.desc())
            .limit(100)
        )
    ).scalars().unique().all()
    now = datetime.now(timezone.utc)
    return [
        {
            "id": e.id,
            "slug": e.slug,
            "title": e.title,
            "championship_name": e.championship_name,
            "simulator": e.simulator,
            "track_name": e.track_name,
            "car_class": e.car_class,
            "status": e.status,
            "eligibility": e.eligibility,
            "effective_status": e.effective_status_at(now),
            **{field: racing_time_utc(getattr(e, field)) for field in EVENT_TIMING_FIELDS},
            "max_entries": e.max_entries,
            "briefing_markdown": e.briefing_markdown,
            "is_featured": e.is_featured,
            "entries_count": len([en for en in e.entries if en.status != "withdrawn"]),
            "results_count": len(e.results),
        }
        for e in rows
    ]


@router.get("/racing/events/{event_id}/entries", response_model=list[RacingEventEntryOut])
async def admin_list_racing_event_entries(
    event_id: str,
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(require_roles("owner", "admin", "steward")),
):
    if await db.scalar(select(RacingEvent.id).where(RacingEvent.id == event_id)) is None:
        raise HTTPException(status_code=404, detail="Racing event not found.")

    rows = (
        await db.execute(
            select(
                EventEntry.id,
                DriverProfile.racing_name,
                EventEntry.status,
                EventEntry.car_number,
                EventEntry.car_model,
                EventEntry.team_name,
                EventEntry.created_at,
            )
            .join(DriverProfile, DriverProfile.id == EventEntry.driver_id)
            .where(EventEntry.event_id == event_id)
            .order_by(EventEntry.created_at, EventEntry.id)
        )
    ).mappings()
    return [{**row, "created_at": racing_time_utc(row["created_at"])} for row in rows]


@router.post("/racing/events", status_code=status.HTTP_201_CREATED)
async def admin_create_racing_event(
    payload: RacingEventUpsertRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "steward")),
):
    slug = make_slug(payload.slug or payload.title)
    dup = (await db.execute(select(RacingEvent.id).where(RacingEvent.slug == slug))).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=409, detail=f"Event slug '{slug}' already exists.")
    evt = RacingEvent(
        slug=slug,
        title=payload.title.strip(),
        championship_name=payload.championship_name,
        simulator=payload.simulator,
        track_name=payload.track_name.strip(),
        car_class=payload.car_class.strip(),
        status=payload.status,
        eligibility=payload.eligibility,
        **payload.model_dump(include=set(EVENT_TIMING_FIELDS)),
        max_entries=payload.max_entries,
        briefing_markdown=payload.briefing_markdown,
        is_featured=payload.is_featured,
    )
    db.add(evt)
    await db.flush()
    _audit(
        db,
        actor=current_user,
        action="admin.racing.event.create",
        resource_type="racing_event",
        resource_id=evt.id,
        request=request,
        metadata={"title": evt.title, "status": evt.status, "eligibility": evt.eligibility},
    )
    await db.commit()
    return {
        "id": evt.id,
        "slug": evt.slug,
        "status": evt.status,
        "eligibility": evt.eligibility,
        "effective_status": evt.effective_status_at(datetime.now(timezone.utc)),
    }


@router.patch("/racing/events/{event_id}")
async def admin_update_racing_event(
    event_id: str,
    payload: dict[str, Any],
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "steward")),
):
    evt = await _lock_admin_race(db, event_id)
    before = {field: getattr(evt, field) for field in RacingEventUpsertRequest.model_fields}
    for field in EVENT_TIMING_FIELDS:
        before[field] = racing_time_utc(before[field])
    store_revision(db, current_user, f"racing-{evt.id}", before)
    previous_status = evt.status
    updates = {
        field: value
        for field, value in payload.items()
        if field in RacingEventUpsertRequest.model_fields and field != "slug"
    }
    if "eligibility" in updates and updates["eligibility"] not in get_args(RacingEventEligibility):
        raise HTTPException(status_code=422, detail="Choose a valid race eligibility rule.")

    try:
        validated = RacingEventUpsertRequest.model_validate({**before, **updates})
    except ValidationError as exc:
        raise RequestValidationError(
            [{**error, "loc": ("body", *error["loc"])} for error in exc.errors(include_context=False)]
        ) from exc
    updates = validated.model_dump(include=set(updates))
    if "max_entries" in updates and updates["max_entries"] is not None:
        occupied = await db.scalar(select(func.count()).select_from(EventEntry).where(
            EventEntry.event_id == evt.id, EventEntry.status.in_(SEATED_ENTRY_STATUSES)))
        if occupied > updates["max_entries"]:
            raise HTTPException(409, "Capacity cannot be lower than the number of seated drivers.")

    changed_schedule = any(
        updates[field] != racing_time_utc(getattr(evt, field))
        for field in updates.keys() & set(EVENT_TIMING_FIELDS)
    )
    changed_race_details = any(
        updates[field] != getattr(evt, field)
        for field in updates.keys() & {"track_name", "simulator", "car_class"}
    )
    if updates:
        # Reject a concurrent save so separate partial edits cannot invalidate a validated schedule.
        result = await db.execute(
            update(RacingEvent)
            .where(RacingEvent.id == event_id, RacingEvent.updated_at == evt.updated_at)
            .values(**updates)
            .execution_options(synchronize_session=False)
        )
        if result.rowcount != 1:
            raise HTTPException(status_code=409, detail="This event changed. Reload the events and try again.")
        await db.refresh(evt)
    cancelled = evt.status == "cancelled" and previous_status != "cancelled"
    published_change = evt.status not in {"draft", "cancelled"} and (changed_schedule or changed_race_details)
    if cancelled or published_change:
        entrants = await db.scalars(
            select(EventEntry.driver_id)
            .where(EventEntry.event_id == evt.id, EventEntry.status.in_((*SEATED_ENTRY_STATUSES, "waitlist")))
            .distinct()
        )
        await race_notice(
            db,
            evt,
            entrants,
            audience="cancelled" if cancelled else "changed",
            title="Race cancelled" if cancelled else "Race details updated",
            message=(
                f"{evt.title} has been cancelled."
                if cancelled
                else f"The details for {evt.title} changed. Open the event to review the latest information."
            ),
        )
    _audit(
        db,
        actor=current_user,
        action="admin.racing.event.update",
        resource_type="racing_event",
        resource_id=evt.id,
        request=request,
        metadata={"status": evt.status, "eligibility": evt.eligibility},
    )
    await db.commit()
    return {
        "id": evt.id,
        "status": evt.status,
        "effective_status": evt.effective_status_at(datetime.now(timezone.utc)),
        "eligibility": evt.eligibility,
    }


@router.post("/racing/events/{event_id}/entries/{entry_id}/confirm")
async def admin_confirm_racing_entry(
    event_id: str,
    entry_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "steward")),
):
    event = await _lock_admin_race(db, event_id)
    entry_row = (
        await db.execute(
            select(EventEntry, DriverProfile, User)
            .join(DriverProfile, DriverProfile.id == EventEntry.driver_id)
            .outerjoin(User, User.id == DriverProfile.user_id)
            .where(EventEntry.id == entry_id, EventEntry.event_id == event.id)
            .with_for_update(of=EventEntry)
        )
    ).one_or_none()
    if entry_row is None:
        raise HTTPException(status_code=404, detail="Event entry not found.")
    entry, driver, driver_user = entry_row
    if entry.status == "confirmed":
        return {"id": entry.id, "status": entry.status}

    now = datetime.now(timezone.utc)
    if event.effective_status_at(now) not in {"upcoming", "registration_open"}:
        raise HTTPException(status_code=409, detail="Entries can only be confirmed before the race.")
    if entry.status not in {"registered", "waitlist"}:
        raise HTTPException(status_code=409, detail="Only registered or waitlisted entries can be confirmed.")
    if driver_user is None:
        raise HTTPException(status_code=409, detail="This entry has no linked driver account.")
    block_reason = racing_registration_block_reason(event, driver_user, driver, now=now)
    if block_reason:
        raise HTTPException(status_code=409, detail=block_reason)

    if entry.status == "waitlist" and event.max_entries is not None:
        occupied = await db.scalar(
            select(func.count(EventEntry.id)).where(
                EventEntry.event_id == event.id, EventEntry.status.in_(SEATED_ENTRY_STATUSES)
            )
        )
        if occupied >= event.max_entries:
            raise HTTPException(status_code=409, detail="The grid is full. A place must be available to confirm a waitlisted driver.")

    previous_status = entry.status
    entry.status = "confirmed"
    await race_notice(
        db, event, [driver.id], audience="confirmed", key=entry.id, title="Race entry confirmed",
        message=f"Your place in {event.title} is confirmed.",
    )
    _audit(
        db,
        actor=current_user,
        action="admin.racing.entry.confirm",
        resource_type="event_entry",
        resource_id=entry.id,
        request=request,
        metadata={"event_id": event.id, "previous_status": previous_status},
    )
    await db.commit()
    return {"id": entry.id, "status": entry.status}


@router.post("/racing/events/{event_id}/reminders")
async def admin_send_racing_reminders(
    event_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "steward")),
):
    event = await _lock_admin_race(db, event_id)
    now = datetime.now(timezone.utc)
    starts_at = racing_time_utc(event.starts_at)
    if starts_at is None or starts_at <= now or event.effective_status_at(now) not in {"upcoming", "registration_open"}:
        raise HTTPException(status_code=409, detail="Portal reminders require an upcoming race with a start time.")

    notified_count = await remind_entrants(db, event)
    if notified_count:
        _audit(
            db,
            actor=current_user,
            action="admin.racing.event.reminder",
            resource_type="racing_event",
            resource_id=event.id,
            request=request,
            metadata={"notified_count": notified_count},
        )
        await db.commit()
    return {"notified_count": notified_count}


@router.post("/racing/events/{event_id}/results", status_code=status.HTTP_201_CREATED)
async def admin_record_verified_race_result(
    event_id: str,
    payload: RaceResultCreateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "steward")),
):
    evt = await _lock_admin_race(db, event_id)
    if evt.effective_status_at(datetime.now(timezone.utc)) != "completed":
        raise HTTPException(409, "Publish results after completing the race.")
    entry = await db.scalar(select(EventEntry).where(
        EventEntry.event_id == event_id, EventEntry.status.in_(SEATED_ENTRY_STATUSES),
        EventEntry.id == payload.entry_id if payload.entry_id else EventEntry.driver_id == payload.driver_id,
    ))
    if not entry or (payload.driver_id and entry.driver_id != payload.driver_id):
        raise HTTPException(422, "Choose a seated participant from this race.")
    if await db.scalar(select(RaceResult.id).where(RaceResult.event_id == event_id,
                        (RaceResult.driver_id == entry.driver_id) | (RaceResult.position == payload.position))):
        raise HTTPException(409, "A result already exists for that driver or finishing position.")
    res = RaceResult(
        event_id=evt.id,
        driver_id=entry.driver_id,
        position=payload.position,
        laps_completed=payload.laps_completed,
        points_awarded=payload.points_awarded,
        status_flag=payload.status_flag,
        verified_by_user_id=current_user.id,
    )
    db.add(res)
    await db.flush()
    _audit(
        db,
        actor=current_user,
        action="admin.racing.result.record",
        resource_type="race_result",
        resource_id=res.id,
        request=request,
        metadata={"event_id": evt.id, "position": res.position},
    )
    await db.commit()
    return {"id": res.id, "position": res.position}


# ---------------------------------------------------------------------------
# 3. Newsroom CRUD (Draft / Scheduled / Published / Archived)
# ---------------------------------------------------------------------------
class NewsArticleCreateRequest(BaseModel):
    title: str = Field(min_length=3, max_length=220)
    slug: str | None = Field(default=None, max_length=160)
    excerpt: str = Field(default="", max_length=400)
    body_markdown: str = Field(default="", max_length=50_000)
    category: str = Field(default="ASRT Announcements", max_length=64)
    cover_image_url: str = Field(default="", max_length=512)
    status: str = Field(default="draft", pattern=r"^(draft|scheduled|published|archived)$")
    scheduled_publish_at: datetime | None = None
    is_featured: bool = False

    @model_validator(mode="after")
    def check_publication(self):
        if len(self.title.strip()) < 3 or not self.category.strip():
            raise ValueError("Provide a title and category.")
        if self.status == "scheduled":
            if not self.scheduled_publish_at or self.scheduled_publish_at.utcoffset() is None:
                raise ValueError("Choose a publication time with a time zone.")
            self.scheduled_publish_at = racing_time_utc(self.scheduled_publish_at)
        else:
            self.scheduled_publish_at = None
        self.cover_image_url = media_url(self.cover_image_url)
        return self


@router.get("/news")
async def admin_list_news(
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(require_roles("owner", "admin", "editor")),
):
    rows = (
        await db.execute(select(NewsArticle).order_by(NewsArticle.created_at.desc()).limit(100))
    ).scalars().all()
    return [
        {
            "id": n.id,
            "slug": n.slug,
            "title": n.title,
            "excerpt": n.excerpt,
            "body_markdown": n.body_markdown,
            "category": n.category,
            "cover_image_url": n.cover_image_url,
            "status": n.status,
            "is_featured": n.is_featured,
            "published_at": n.published_at.isoformat() if n.published_at else None,
            "scheduled_publish_at": racing_time_utc(n.scheduled_publish_at),
        }
        for n in rows
    ]


@router.post("/news", status_code=status.HTTP_201_CREATED)
async def admin_create_news(
    payload: NewsArticleCreateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "editor")),
):
    slug = make_slug(payload.slug or payload.title)
    dup = (await db.execute(select(NewsArticle.id).where(NewsArticle.slug == slug))).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=409, detail=f"News slug '{slug}' already exists.")
    art = NewsArticle(
        slug=slug,
        title=payload.title.strip(),
        excerpt=payload.excerpt.strip(),
        body_markdown=payload.body_markdown,
        category=payload.category.strip(),
        cover_image_url=payload.cover_image_url.strip(),
        status=payload.status,
        scheduled_publish_at=payload.scheduled_publish_at,
        published_at=datetime.now(timezone.utc) if payload.status == "published" else None,
        is_featured=payload.is_featured,
        author_user_id=current_user.id,
    )
    db.add(art)
    await db.flush()
    _audit(
        db,
        actor=current_user,
        action="admin.news.create",
        resource_type="news_article",
        resource_id=art.id,
        request=request,
        metadata={"slug": art.slug, "status": art.status},
    )
    await db.commit()
    return {"id": art.id, "slug": art.slug, "status": art.status}


@router.patch("/news/{article_id}")
async def admin_update_news(
    article_id: str,
    payload: dict[str, Any],
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "editor")),
):
    art = (await db.execute(select(NewsArticle).where(NewsArticle.id == article_id))).scalar_one_or_none()
    if art is None:
        raise HTTPException(status_code=404, detail="News article not found.")
    before = {field: getattr(art, field) for field in NewsArticleCreateRequest.model_fields}
    before["scheduled_publish_at"] = racing_time_utc(art.scheduled_publish_at)
    try:
        updates = NewsArticleCreateRequest.model_validate({**before, **payload})
    except ValidationError as exc:
        raise HTTPException(422, exc.errors()[0]["msg"]) from exc
    store_revision(db, current_user, f"news-{art.id}", before)
    for field, value in updates.model_dump(exclude={"slug"}).items():
        setattr(art, field, value)
    if art.status == "published" and before["status"] != "published":
        art.published_at = datetime.now(timezone.utc)
    _audit(
        db,
        actor=current_user,
        action="admin.news.update",
        resource_type="news_article",
        resource_id=art.id,
        request=request,
        metadata={"status": art.status},
    )
    await db.commit()
    return {"id": art.id, "status": art.status}


@router.delete("/news/{article_id}")
async def admin_delete_news(
    article_id: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    art = (await db.execute(select(NewsArticle).where(NewsArticle.id == article_id))).scalar_one_or_none()
    if art is None:
        raise HTTPException(status_code=404, detail="News article not found.")
    await db.delete(art)
    _audit(
        db,
        actor=current_user,
        action="admin.news.delete",
        resource_type="news_article",
        resource_id=article_id,
        request=request,
    )
    await db.commit()
    return {"status": "deleted", "id": article_id}


# ---------------------------------------------------------------------------
# 4. Contact Enquiries Management
# ---------------------------------------------------------------------------
@router.get("/enquiries")
async def admin_list_enquiries(
    status_filter: str | None = Query(default=None, alias="status"),
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(require_roles("owner", "admin")),
):
    query = select(ContactEnquiry).order_by(ContactEnquiry.created_at.desc())
    if status_filter:
        query = query.where(ContactEnquiry.status == status_filter)
    rows = (await db.execute(query.limit(200))).scalars().all()
    return [
        {
            "id": e.id,
            "enquiry_type": e.enquiry_type,
            "sender_name": e.sender_name,
            "sender_email": e.sender_email,
            "organization": e.organization,
            "discord_handle": e.discord_handle,
            "subject": e.subject,
            "message": e.message,
            "status": e.status,
            "created_at": e.created_at.isoformat(),
        }
        for e in rows
    ]


@router.patch("/enquiries/{enquiry_id}")
async def admin_update_enquiry_status(
    enquiry_id: str,
    payload: dict[str, str],
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    enq = (await db.execute(select(ContactEnquiry).where(ContactEnquiry.id == enquiry_id))).scalar_one_or_none()
    if enq is None:
        raise HTTPException(status_code=404, detail="Enquiry not found.")
    new_status = payload.get("status", "")
    if new_status not in ("new", "reviewed", "replied", "archived"):
        raise HTTPException(status_code=400, detail="Invalid enquiry status.")
    enq.status = new_status
    _audit(
        db,
        actor=current_user,
        action="admin.enquiry.status",
        resource_type="contact_enquiry",
        resource_id=enq.id,
        request=request,
        metadata={"status": new_status},
    )
    await db.commit()
    return {"id": enq.id, "status": enq.status}


# ---------------------------------------------------------------------------
# 5. Media Library (Magic-Byte Validated, Originals Preserved)
# ---------------------------------------------------------------------------
@router.get("/media")
async def admin_list_media(
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(require_roles("owner", "admin", "editor")),
):
    rows = (
        await db.execute(select(MediaAsset).where(MediaAsset.folder != "drivers").order_by(MediaAsset.created_at.desc()).limit(100))
    ).scalars().all()
    return [
        {
            "id": m.id,
            "filename": m.filename,
            "original_filename": m.original_filename,
            "mime_type": m.mime_type,
            "byte_size": m.byte_size,
            "public_url": m.public_url,
            "folder": m.folder,
            "alt_text": m.alt_text,
            "created_at": m.created_at.isoformat(),
        }
        for m in rows
    ]


@router.post("/media/upload", status_code=status.HTTP_201_CREATED)
async def admin_upload_media(
    request: Request,
    file: UploadFile = File(...),
    folder: str = Query(default="cms"),
    alt_text: str = Query(default=""),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "editor")),
):
    content = await file.read()
    safe_name, _ext = validate_upload(
        filename=file.filename or "upload.png",
        content_type=file.content_type or "",
        content=content,
        allow_video=True,
    )
    safe_folder = re.sub(r"[^a-z0-9_-]+", "", folder.lower())[:32] or "cms"
    if safe_folder == "drivers":
        raise HTTPException(status_code=422, detail="Reserved media folder.")
    settings = get_settings()
    target_dir = Path(settings.media_local_root) / safe_folder
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / safe_name
    target.write_bytes(content)

    public_url = f"/api/v1/public/media/{safe_folder}/{safe_name}"
    asset = MediaAsset(
        filename=safe_name,
        payload=content if settings.media_storage_backend == "database" else None,
        original_filename=Path(file.filename or safe_name).name[:255],
        mime_type=(file.content_type or "application/octet-stream")[:100],
        byte_size=len(content),
        storage_path=str(target),
        public_url=public_url,
        folder=safe_folder,
        alt_text=alt_text[:255],
        is_original_preserved=True,
        uploaded_by_user_id=current_user.id,
    )
    db.add(asset)
    await db.flush()
    _audit(
        db,
        actor=current_user,
        action="admin.media.upload",
        resource_type="media_asset",
        resource_id=asset.id,
        request=request,
        metadata={"filename": safe_name, "bytes": len(content)},
    )
    await db.commit()
    return {"id": asset.id, "public_url": public_url, "original_filename": asset.original_filename}


@router.get("/cms/pages/{slug}/versions")
async def admin_list_page_versions(
    slug: str,
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(require_roles("owner", "admin", "editor")),
):
    page = (await db.execute(select(SitePage).where(SitePage.slug == slug))).scalar_one_or_none()
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found.")
    versions = (
        await db.execute(
            select(PageVersion)
            .where(PageVersion.page_id == page.id)
            .order_by(PageVersion.version_number.desc())
            .limit(20)
        )
    ).scalars().all()
    return [
        {
            "id": v.id,
            "version_number": v.version_number,
            "change_summary": v.change_summary,
            "created_at": v.created_at.isoformat(),
        }
        for v in versions
    ]


@router.post("/cms/pages/{slug}/rollback/{version_number}")
async def admin_rollback_page_version(
    slug: str,
    version_number: int,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    page = (
        await db.execute(
            select(SitePage).options(selectinload(SitePage.sections)).where(SitePage.slug == slug)
        )
    ).scalar_one_or_none()
    if page is None:
        raise HTTPException(status_code=404, detail="Page not found.")
    ver = (
        await db.execute(
            select(PageVersion).where(
                PageVersion.page_id == page.id, PageVersion.version_number == version_number
            )
        )
    ).scalar_one_or_none()
    if ver is None:
        raise HTTPException(status_code=404, detail="Version snapshot not found.")

    snap_by_key = {s["section_key"]: s for s in (ver.snapshot_json or {}).get("sections", [])}
    for sec in page.sections:
        snap = snap_by_key.get(sec.section_key)
        if snap:
            sec.title = snap.get("title", sec.title)
            sec.sort_order = snap.get("sort_order", sec.sort_order)
            sec.is_visible = snap.get("is_visible", sec.is_visible)
            sec.content_json = snap.get("content_json", sec.content_json)
            for field in ("style_json", "animation_json", "responsive_json"):
                if field in snap:
                    setattr(sec, field, snap[field])

    _audit(
        db,
        actor=current_user,
        action="cms.page.rollback",
        resource_type="site_page",
        resource_id=page.id,
        request=request,
        metadata={"slug": slug, "rolled_back_to_version": version_number},
    )
    await db.commit()
    return {"status": "rolled_back", "version_number": version_number}


# ---------------------------------------------------------------------------
# 6. Staff & Granular Permissions (Strict Owner Lock-Out Protection!)
# ---------------------------------------------------------------------------
class StaffInviteRequest(BaseModel):
    email: EmailStr
    display_name: str = Field(min_length=2, max_length=120)
    password: str = Field(min_length=10, max_length=128)
    role: str = Field(pattern=r"^(admin|editor|steward)$")
    permissions: list[str] = Field(default_factory=list)


class StaffUpdateRequest(BaseModel):
    role: str | None = Field(default=None, pattern=r"^(admin|editor|steward|driver)$")
    permissions: list[str] | None = None
    is_active: bool | None = None


@router.get("/staff")
async def admin_list_staff(
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(require_roles("owner")),
):
    rows = (
        await db.execute(
            select(User)
            .where(User.role.in_(["owner", "admin", "editor", "steward"]))
            .order_by(User.created_at.asc())
        )
    ).scalars().all()
    return {
        "available_permissions": ALL_STAFF_PERMISSIONS,
        "staff": [
            {
                "id": u.id,
                "email": u.email,
                "display_name": u.display_name,
                "role": u.role,
                "permissions": u.permissions_json or [],
                "is_active": u.is_active,
                "last_login_at": u.last_login_at.isoformat() if u.last_login_at else None,
            }
            for u in rows
        ],
    }


@router.post("/staff/invite", status_code=status.HTTP_201_CREATED)
async def owner_invite_staff(
    payload: StaffInviteRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner")),
):
    """Only the Owner can invite new staff members with granular permissions."""
    email_norm = payload.email.lower().strip()
    dup = (await db.execute(select(User.id).where(User.email == email_norm))).scalar_one_or_none()
    if dup:
        raise HTTPException(status_code=409, detail="A user with this email already exists.")
    valid_perms = [p for p in payload.permissions if p in ALL_STAFF_PERMISSIONS]
    staff = User(
        email=email_norm,
        password_hash=hash_password(payload.password),
        display_name=payload.display_name.strip(),
        role=payload.role,
        permissions_json=valid_perms,
        invited_by_user_id=current_user.id,
        is_active=True,
    )
    db.add(staff)
    await db.flush()
    _audit(
        db,
        actor=current_user,
        action="owner.staff.invite",
        resource_type="user",
        resource_id=staff.id,
        request=request,
        metadata={"role": staff.role, "permissions": valid_perms},
    )
    await db.commit()
    return {"id": staff.id, "role": staff.role, "permissions": valid_perms}


@router.patch("/staff/{user_id}")
async def admin_update_staff(
    user_id: str,
    payload: StaffUpdateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner")),
):
    """Strictly protects Owner accounts: NO admin can ever demote, alter, or deactivate an Owner."""
    target = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if target is None:
        raise HTTPException(status_code=404, detail="Staff user not found.")
    if target.role not in ("admin", "editor", "steward"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only existing staff accounts can be edited here. Owners are protected.",
        )
    if payload.role is not None:
        target.role = payload.role
    if payload.permissions is not None:
        target.permissions_json = [p for p in payload.permissions if p in ALL_STAFF_PERMISSIONS]
    if payload.is_active is not None:
        target.is_active = payload.is_active
    target.session_version += 1
    _audit(
        db,
        actor=current_user,
        action="admin.staff.update",
        resource_type="user",
        resource_id=target.id,
        request=request,
        metadata={"role": target.role, "is_active": target.is_active},
    )
    await db.commit()
    return {"id": target.id, "role": target.role, "is_active": target.is_active}


# ---------------------------------------------------------------------------
# 7. ARC Service Tokens, Webhooks & System Health / Backups Overview
# ---------------------------------------------------------------------------
@router.get("/system/health")
async def admin_system_health_and_integrations(
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(require_roles("owner")),
):
    settings = get_settings()
    tokens = (
        await db.execute(select(ApiServiceToken).order_by(ApiServiceToken.created_at.desc()))
    ).scalars().all()
    webhooks = (
        await db.execute(select(WebhookEndpoint).order_by(WebhookEndpoint.created_at.desc()))
    ).scalars().all()
    media_count = (await db.execute(select(func.count(MediaAsset.id)))).scalar_one() or 0
    return {
        "environment": settings.asrt_env,
        "database_mode": "sqlite-local-dev" if settings.is_sqlite else "postgresql",
        "providers": {
            "steam_openid": True,
            "steam_web_api_key_set": bool(settings.steam_web_api_key),
            "discord_oauth_configured": bool(settings.discord_client_id and settings.discord_client_secret),
            "iracing_oauth_configured": bool(settings.iracing_client_id),
        },
        "media_assets_count": int(media_count),
        "arc_service_tokens": [
            {
                "id": t.id,
                "name": t.name,
                "service_type": t.service_type,
                "token_prefix": t.token_prefix,
                "scopes": t.scopes_json or [],
                "is_active": t.is_active,
                "last_used_at": t.last_used_at.isoformat() if t.last_used_at else None,
            }
            for t in tokens
        ],
        "webhooks": [
            {
                "id": w.id,
                "name": w.name,
                "target_url": w.target_url,
                "subscribed_events": w.subscribed_events_json or [],
                "is_active": w.is_active,
            }
            for w in webhooks
        ],
        "backup_note": (
            "Local dev database is stored at apps/api/asrt_dev.db. Production automated "
            "PostgreSQL backup & restore scripts are ready in infra/scripts/backup.sh and restore-verify.sh."
        ),
    }


# ---------------------------------------------------------------------------
# 8. Owner-Managed Homepage Banner (Upload, Crop, Preview, Publish, Unpublish, Rollback)
# ---------------------------------------------------------------------------
class HomepageBannerCropRequest(BaseModel):
    focal_x: int = Field(default=50, ge=0, le=100)
    focal_y: int = Field(default=50, ge=0, le=100)
    zoom: float = Field(default=1.0, ge=1.0, le=2.0)
    overlay_opacity: float = Field(default=0.55, ge=0.15, le=0.88)
    alt_text: str = Field(default="ASRT Official Homepage Banner", max_length=240)


async def _get_hero_section(db: AsyncSession) -> tuple[SitePage, PageSection]:
    page = (
        await db.execute(
            select(SitePage)
            .options(selectinload(SitePage.sections))
            .where(SitePage.slug == "home")
        )
    ).scalar_one_or_none()
    if page is None:
        raise HTTPException(status_code=404, detail="Home page not found.")
    hero = next((s for s in page.sections if s.section_type == "cinematic_hero"), None)
    if hero is None:
        raise HTTPException(status_code=404, detail="Hero section not found.")
    return page, hero


def _banner_response(hero: PageSection) -> dict[str, Any]:
    c = dict(hero.content_json or {})
    return {
        "draft": c.get("banner_draft"),
        "published": c.get("banner_published"),
        "previous_published": c.get("banner_previous_published"),
    }


@router.get("/homepage-banner")
async def admin_get_homepage_banner(
    db: AsyncSession = Depends(get_db),
    _u: User = Depends(require_roles("owner", "admin", "editor")),
):
    _, hero = await _get_hero_section(db)
    return _banner_response(hero)


@router.post("/homepage-banner/upload", status_code=status.HTTP_201_CREATED)
async def admin_upload_homepage_banner(
    request: Request,
    file: UploadFile = File(...),
    alt_text: str = Query(default="ASRT Official Homepage Banner"),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "editor")),
):
    """
    Validates uploaded banner file type, magic bytes, file size, and minimum dimensions,
    stores it safely under storage/uploads/banners, and saves it strictly as a DRAFT
    (never publishing automatically!).
    """
    content = await file.read()
    mime = (file.content_type or "").lower().strip()
    safe_name, _ext = validate_upload(
        filename=file.filename or "banner.png",
        content_type=mime,
        content=content,
        allow_video=False,
    )
    width, height = validate_banner_image_dimensions(content, mime)

    settings = get_settings()
    target_dir = Path(settings.media_local_root) / "banners"
    target_dir.mkdir(parents=True, exist_ok=True)
    target = target_dir / safe_name
    target.write_bytes(content)

    public_url = f"/api/v1/public/media/banners/{safe_name}"
    asset = MediaAsset(
        filename=safe_name,
        payload=content if settings.media_storage_backend == "database" else None,
        original_filename=Path(file.filename or safe_name).name[:255],
        mime_type=mime[:100],
        byte_size=len(content),
        width=width,
        height=height,
        storage_path=str(target),
        public_url=public_url,
        folder="banners",
        alt_text=alt_text[:240],
        is_original_preserved=True,
        uploaded_by_user_id=current_user.id,
    )
    db.add(asset)
    await db.flush()

    _, hero = await _get_hero_section(db)
    now_iso = datetime.now(timezone.utc).isoformat()
    c = dict(hero.content_json or {})
    c["banner_draft"] = {
        "asset_id": asset.id,
        "image_url": public_url,
        "original_filename": asset.original_filename,
        "width": width,
        "height": height,
        "byte_size": len(content),
        "focal_x": 50,
        "focal_y": 50,
        "zoom": 1.0,
        "overlay_opacity": 0.55,
        "alt_text": alt_text.strip()[:240] or "ASRT Official Homepage Banner",
        "updated_at": now_iso,
    }
    hero.content_json = c
    _audit(
        db,
        actor=current_user,
        action="admin.homepage_banner.upload_draft",
        resource_type="media_asset",
        resource_id=asset.id,
        request=request,
        metadata={"width": width, "height": height, "bytes": len(content)},
    )
    await db.commit()
    await db.refresh(hero)
    return _banner_response(hero)


@router.patch("/homepage-banner/draft")
async def admin_update_homepage_banner_draft(
    payload: HomepageBannerCropRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin", "editor")),
):
    """Updates crop focal-point, zoom, and scrim opacity on the DRAFT banner only (never auto-publishes)."""
    _, hero = await _get_hero_section(db)
    c = dict(hero.content_json or {})
    draft = dict(c.get("banner_draft") or c.get("banner_published") or {})
    if not draft or not draft.get("image_url"):
        raise HTTPException(
            status_code=400,
            detail="Upload a homepage banner image first before adjusting crop or preview settings.",
        )
    draft["focal_x"] = payload.focal_x
    draft["focal_y"] = payload.focal_y
    draft["zoom"] = round(float(payload.zoom), 2)
    draft["overlay_opacity"] = round(float(payload.overlay_opacity), 2)
    draft["alt_text"] = payload.alt_text.strip()[:240] or "ASRT Official Homepage Banner"
    draft["updated_at"] = datetime.now(timezone.utc).isoformat()
    c["banner_draft"] = draft
    hero.content_json = c
    _audit(
        db,
        actor=current_user,
        action="admin.homepage_banner.update_draft",
        resource_type="page_section",
        resource_id=hero.id,
        request=request,
        metadata={"focal_x": payload.focal_x, "focal_y": payload.focal_y, "zoom": draft["zoom"]},
    )
    await db.commit()
    await db.refresh(hero)
    return _banner_response(hero)


@router.post("/homepage-banner/publish")
async def admin_publish_homepage_banner(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    """Publishes the current draft banner, retaining the prior published version for safe rollback."""
    page, hero = await _get_hero_section(db)
    c = dict(hero.content_json or {})
    draft = c.get("banner_draft")
    if not draft or not draft.get("image_url"):
        raise HTTPException(status_code=400, detail="No draft homepage banner available to publish.")

    now = datetime.now(timezone.utc)
    if c.get("banner_published"):
        c["banner_previous_published"] = dict(c["banner_published"])
    published = {**draft, "published_at": now.isoformat(), "is_published": True}
    c["banner_published"] = published
    c["hero_media_type"] = "image"
    c["hero_image_url"] = published["image_url"]
    c["hero_mobile_image_url"] = published["image_url"]
    hero.content_json = c

    # Snapshot into PageVersion for full CMS history
    latest_ver = (
        await db.execute(
            select(func.max(PageVersion.version_number)).where(PageVersion.page_id == page.id)
        )
    ).scalar_one() or 0
    db.add(
        PageVersion(
            page_id=page.id,
            version_number=int(latest_ver) + 1,
            status="published",
            change_summary=f"Published homepage banner ({published.get('original_filename', 'banner')}).",
            snapshot_json={
                "sections": [
                    {
                        "section_key": s.section_key,
                        "section_type": s.section_type,
                        "title": s.title,
                        "sort_order": s.sort_order,
                        "is_visible": s.is_visible,
                        "content_json": s.content_json,
                        "style_json": s.style_json,
                        "animation_json": s.animation_json,
                    }
                    for s in sorted(page.sections, key=lambda x: x.sort_order)
                ]
            },
            created_by_user_id=current_user.id,
            published_at=now,
        )
    )
    _audit(
        db,
        actor=current_user,
        action="admin.homepage_banner.publish",
        resource_type="page_section",
        resource_id=hero.id,
        request=request,
        metadata={"image_url": published["image_url"]},
    )
    await db.commit()
    await db.refresh(hero)
    return _banner_response(hero)


@router.post("/homepage-banner/unpublish")
async def admin_unpublish_homepage_banner(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    """Unpublishes the active banner (public homepage reverts cleanly to telemetry canvas) while preserving rollback."""
    _, hero = await _get_hero_section(db)
    c = dict(hero.content_json or {})
    if c.get("banner_published"):
        c["banner_previous_published"] = dict(c["banner_published"])
    c["banner_published"] = None
    c["hero_media_type"] = "telemetry"
    c["hero_image_url"] = ""
    c["hero_mobile_image_url"] = ""
    hero.content_json = c
    _audit(
        db,
        actor=current_user,
        action="admin.homepage_banner.unpublish",
        resource_type="page_section",
        resource_id=hero.id,
        request=request,
    )
    await db.commit()
    await db.refresh(hero)
    return _banner_response(hero)


@router.post("/homepage-banner/rollback")
async def admin_rollback_homepage_banner(
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    """Restores the previously published homepage banner safely."""
    _, hero = await _get_hero_section(db)
    c = dict(hero.content_json or {})
    prev = c.get("banner_previous_published")
    if not prev or not prev.get("image_url"):
        raise HTTPException(
            status_code=400, detail="No previous published homepage banner available to restore."
        )
    current_pub = c.get("banner_published")
    restored = {**prev, "published_at": datetime.now(timezone.utc).isoformat(), "is_published": True}
    c["banner_published"] = restored
    c["banner_draft"] = dict(restored)
    if current_pub:
        c["banner_previous_published"] = dict(current_pub)
    c["hero_media_type"] = "image"
    c["hero_image_url"] = restored["image_url"]
    c["hero_mobile_image_url"] = restored["image_url"]
    hero.content_json = c
    _audit(
        db,
        actor=current_user,
        action="admin.homepage_banner.rollback",
        resource_type="page_section",
        resource_id=hero.id,
        request=request,
        metadata={"restored_image_url": restored["image_url"]},
    )
    await db.commit()
    await db.refresh(hero)
    return _banner_response(hero)
