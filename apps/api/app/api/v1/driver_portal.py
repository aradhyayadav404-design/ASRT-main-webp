from datetime import datetime, timezone
from pathlib import Path
import re
from uuid import UUID

from fastapi import APIRouter, Depends, File, HTTPException, Response, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.access_policy import (
    can_preview_driver_directory,
    evaluate_access_context,
    get_discord_membership_verification,
    is_steam_identity_verified,
    provider_time_utc,
)
from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import clear_session_cookie, get_current_user, get_optional_current_user
from app.core.uploads import validate_upload
from app.models.cms import MediaAsset
from app.models.content import NewsletterSubscriber
from app.models.notifications import DriverEmailChallenge
from app.models.drivers import (
    DriverNotification,
    DriverProfile,
    DriverProviderSyncJob,
    DriverSimulatorProfile,
    TeamMembershipRequest,
)
from app.models.racing import SEATED_ENTRY_STATUSES, EventEntry, RaceResult, RacingEvent, racing_time_utc
from app.models.users import User
from app.services.notifications import race_notice
from app.services.racing_eligibility import lock_racing_event, racing_registration_block_reason
from app.services.steam import steam_reconnect_hash
from app.services.sim_sync import (
    STEAM_SIMULATOR_APPIDS,
    iracing_adapter,
    is_eligible_for_directory,
    sync_driver_steam_simulators,
)
from app.schemas.driver_portal import (
    AccountDeleteRequest,
    DriverNotificationOut,
    DriverProfileSelfOut,
    DriverProfileUpdateRequest,
    EventRegistrationRequest,
    OnboardingSaveRequest,
    PrivacySettingsUpdateRequest,
    SimulatorUpsertRequest,
    TeamMembershipRequestCreate,
    TeamMembershipRequestOut,
)
from app.schemas.platform import DriverSimulatorOut, RacingEventCardOut

router = APIRouter(prefix="/driver", tags=["Driver Portal & Onboarding"])

SAFE_FILENAME_RE = re.compile(r"^[a-f0-9]{32}\.(jpg|png|webp)$")


INSTAGRAM_URL_RE = re.compile(
    r"^https://(?:www\.|m\.)?instagram\.com/[A-Za-z0-9._-]+/?(?:\?[^\s]*)?$",
    re.IGNORECASE,
)
YOUTUBE_URL_RE = re.compile(
    r"^https://(?:www\.|m\.)?(?:youtube\.com/(?:@[A-Za-z0-9._-]+|channel/[A-Za-z0-9_-]+|c/[A-Za-z0-9._-]+|user/[A-Za-z0-9._-]+)|youtu\.be/[A-Za-z0-9_-]+)/?(?:\?[^\s]*)?$",
    re.IGNORECASE,
)
HANDLE_RE = re.compile(r"^@?([A-Za-z0-9._-]{2,60})$")


def _clean_social_links(raw: dict[str, str] | None) -> dict[str, str]:
    """
    Supports ONLY approved ASRT driver social platforms: Instagram and YouTube (no TikTok).
    Accepts full HTTPS platform URLs or @handles (normalized cleanly to canonical HTTPS URLs).
    Rejects untrusted domains or disallowed platforms with HTTP 400.
    """
    if not raw:
        return {}
    cleaned: dict[str, str] = {}
    for k, v in raw.items():
        key = k.strip().lower()[:32]
        val = (v or "").strip()[:300]
        if not val:
            continue
        if key == "tiktok":
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="TikTok links are not supported on ASRT driver profiles. Use Instagram or YouTube.",
            )
        if key not in ("instagram", "youtube"):
            continue
        if key == "instagram":
            if INSTAGRAM_URL_RE.match(val):
                cleaned["instagram"] = val
            else:
                m = HANDLE_RE.match(val)
                if m:
                    cleaned["instagram"] = f"https://www.instagram.com/{m.group(1)}/"
                else:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Instagram link must be a valid https://instagram.com/... URL or @username.",
                    )
        elif key == "youtube":
            if YOUTUBE_URL_RE.match(val):
                cleaned["youtube"] = val
            else:
                m = HANDLE_RE.match(val)
                if m:
                    cleaned["youtube"] = f"https://www.youtube.com/@{m.group(1)}"
                else:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="YouTube link must be a valid https://youtube.com/... URL or @handle.",
                    )
    return cleaned


async def _get_driver_for_user(user: User, db: AsyncSession) -> DriverProfile:
    res = await db.execute(
        select(DriverProfile)
        .options(
            selectinload(DriverProfile.simulators),
            selectinload(DriverProfile.team_requests),
            selectinload(DriverProfile.notifications),
        )
        .where(DriverProfile.user_id == user.id)
    )
    driver = res.scalar_one_or_none()
    if driver is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No driver profile linked to this account. Sign in with Steam to create one.",
        )
    return driver


@router.get("/dashboard")
async def get_driver_dashboard(
    event: UUID | None = None,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Complete Driver Portal dashboard aggregate — real persisted data only, zero fabricated stats."""
    driver = await _get_driver_for_user(user, db)
    settings = get_settings()

    # Registered event entries + discoverable upcoming events
    now = datetime.now(timezone.utc)

    def event_card(race: RacingEvent) -> dict:
        return {
            **RacingEventCardOut.from_event(race, now).model_dump(mode="json"),
            "registration_block_reason": racing_registration_block_reason(race, user, driver, now=now),
        }

    entries_res = await db.execute(
        select(EventEntry, RacingEvent)
        .join(RacingEvent, EventEntry.event_id == RacingEvent.id)
        .where(EventEntry.driver_id == driver.id, EventEntry.status != "withdrawn")
        .order_by(RacingEvent.starts_at.asc())
    )
    registrations = [
        {
            "entry_id": entry.id,
            "event_id": evt.id,
            "event_slug": evt.slug,
            "event_title": evt.title,
            "simulator": evt.simulator,
            "track_name": evt.track_name,
            "car_class": evt.car_class,
            "event_status": evt.effective_status_at(now),
            "starts_at": racing_time_utc(evt.starts_at),
            "car_number": entry.car_number,
            "car_model": entry.car_model,
            "team_name": entry.team_name,
            "entry_status": entry.status,
        }
        for entry, evt in entries_res.all()
    ]

    upcoming_res = await db.execute(
        select(RacingEvent)
        .where(RacingEvent.active_at(now))
        .order_by(RacingEvent.starts_at.asc())
        .limit(20)
    )
    upcoming_events = [event_card(e) for e in upcoming_res.scalars()]
    selected_event = None
    if event is not None:
        selected_event = await db.scalar(
            select(RacingEvent).where(RacingEvent.id == str(event), RacingEvent.status != "draft")
        )

    # Verified race results history
    results_res = await db.execute(
        select(RaceResult, RacingEvent)
        .join(RacingEvent, RaceResult.event_id == RacingEvent.id)
        .where(RaceResult.driver_id == driver.id)
        .order_by(RacingEvent.starts_at.desc())
    )
    race_history = [
        {
            "result_id": r.id,
            "event_id": evt.id,
            "event_title": evt.title,
            "simulator": evt.simulator,
            "track_name": evt.track_name,
            "position": r.position,
            "laps_completed": r.laps_completed,
            "points_awarded": r.points_awarded,
            "status_flag": r.status_flag,
            "verified": r.verified_by_user_id is not None,
            "date": evt.starts_at.isoformat() if evt.starts_at else None,
        }
        for r, evt in results_res.all()
    ]

    account_status_at = datetime.now(timezone.utc)
    steam_verified = is_steam_identity_verified(driver)
    discord_membership = get_discord_membership_verification(
        driver, settings.discord_membership_verification_ttl_hours, now=account_status_at
    )
    social_access = evaluate_access_context(
        user, driver, allow_staff_preview=False, now=account_status_at
    ).state == "verified_member"
    notifications = sorted(
        (n for n in driver.notifications if social_access or n.category != "social"),
        key=lambda n: n.created_at,
        reverse=True,
    )
    team_requests = sorted(driver.team_requests, key=lambda r: r.created_at, reverse=True)

    sync_jobs_rows = (
        await db.execute(
            select(DriverProviderSyncJob)
            .where(DriverProviderSyncJob.driver_id == driver.id)
            .order_by(DriverProviderSyncJob.created_at.desc())
            .limit(10)
        )
    ).scalars().all()

    return {
        "profile": DriverProfileSelfOut.model_validate(driver).model_dump(mode="json"),
        "simulators": [
            DriverSimulatorOut.model_validate(s).model_dump(mode="json")
            for s in driver.simulators if is_eligible_for_directory(s, s.simulator)
        ],
        "sync_jobs": [
            {
                "id": j.id,
                "provider": j.provider,
                "triggered_by": j.triggered_by,
                "status": j.status,
                "games_detected": j.games_detected,
                "details": j.details_json,
                "error_message": j.error_message,
                "created_at": provider_time_utc(j.created_at),
            }
            for j in sync_jobs_rows
        ],
        "iracing_status": iracing_adapter.get_status(),
        "discord_notify_enabled": driver.discord_notify_enabled,
        "team_requests": [
            TeamMembershipRequestOut.model_validate(t).model_dump(mode="json")
            for t in team_requests
        ],
        "registrations": registrations,
        "upcoming_events": upcoming_events,
        "selected_event": event_card(selected_event) if selected_event is not None else None,
        "race_history": race_history,
        "social_access": social_access,
        "notifications": [
            DriverNotificationOut.model_validate(n).model_dump(mode="json")
            for n in notifications[:30]
        ],
        "unread_notifications_count": sum(1 for n in notifications if not n.is_read),
        "connected_accounts": {
            "steam": {
                "connected": bool((driver.steam_id_64 or "").strip()),
                "verified_ownership": steam_verified,
                "verified_at": provider_time_utc(driver.steam_verified_at) if steam_verified else None,
                "steam_id_64": driver.steam_id_64,
                "steam_profile_url": driver.steam_profile_url,
                "steam_display_name": driver.steam_display_name,
                "import_source": driver.steam_import_source,
                "steam_web_api_configured": bool(settings.steam_web_api_key.strip()),
            },
            "discord": {
                "connected": discord_membership.status != "not_connected",
                "discord_user_id": driver.discord_user_id,
                "discord_username": driver.discord_username,
                "linked_at": (
                    provider_time_utc(driver.discord_linked_at)
                    if discord_membership.status != "not_connected" else None
                ),
                "discord_server_member_verified": discord_membership.status == "verified",
                "membership_status": discord_membership.status,
                "verified_at": discord_membership.verified_at,
                "verification_expires_at": discord_membership.expires_at,
                "oauth_configured": bool(
                    settings.discord_client_id.strip() and settings.discord_client_secret.strip()
                ),
                "membership_check_configured": bool(
                    settings.discord_bot_token.strip() and settings.discord_guild_id.strip()
                ),
            },
        },
        "security": {
            "auth_method": (
                "Simulated Local QA Session (NOT Real Steam)"
                if driver.steam_import_source == "simulated_local_test"
                else "Official Steam OpenID 2.0 (Passwordless)"
            ),
            "password_stored_by_asrt": False,
            "session_cookie_httponly": True,
            "session_expiry_minutes": settings.jwt_access_token_expire_minutes,
            "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        },
    }


@router.patch("/onboarding")
async def save_onboarding_progress(
    payload: OnboardingSaveRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Saves partial onboarding progress at any step or finalizes onboarding cleanly."""
    driver = await _get_driver_for_user(user, db)
    now = datetime.now(timezone.utc)

    if payload.racing_name is not None:
        driver.racing_name = payload.racing_name.strip()
        user.display_name = driver.racing_name
    if payload.real_name is not None:
        driver.real_name = payload.real_name.strip() or None
    if payload.country_code is not None:
        driver.country_code = payload.country_code.strip().upper()[:8]
    if payload.car_number is not None:
        driver.car_number = payload.car_number.strip()[:16] or None
    if payload.bio is not None:
        driver.bio = payload.bio.strip()
    if payload.experience_level is not None:
        driver.experience_level = payload.experience_level.strip()[:64]
    if payload.preferred_classes is not None:
        driver.preferred_classes_json = [c.strip()[:48] for c in payload.preferred_classes if c.strip()]
    # A connected Discord identity is writable only by the verified provider.
    if payload.discord_username is not None and not driver.discord_user_id:
        driver.discord_username = payload.discord_username.strip()[:120] or None
    if payload.social_links is not None:
        driver.social_links_json = _clean_social_links(payload.social_links)
    if payload.achievements is not None:
        # Strictly enforce self_declared on user-submitted achievements
        driver.achievements_json = [
            {
                "title": a.title.strip(),
                "simulator": a.simulator.strip(),
                "year": a.year,
                "notes": a.notes.strip(),
                "verification_status": "self_declared",
            }
            for a in payload.achievements
        ]

    # Upsert self-declared simulators if supplied
    if payload.simulators is not None:
        existing_by_sim = {s.simulator.lower(): s for s in driver.simulators}
        for sim_in in payload.simulators:
            key = sim_in.simulator.lower().strip()
            if key in existing_by_sim:
                row = existing_by_sim[key]
                row.in_game_name = sim_in.in_game_name
                row.primary_class = sim_in.primary_class
                if sim_in.experience_notes is not None:
                    stats = dict(row.stats_json or {})
                    stats["experience_notes"] = sim_in.experience_notes
                    row.stats_json = stats
            else:
                db.add(
                    DriverSimulatorProfile(
                        driver_id=driver.id,
                        simulator=key,
                        in_game_name=sim_in.in_game_name,
                        primary_class=sim_in.primary_class,
                        verification_status="self_declared",
                        verification_source="Driver Onboarding",
                        stats_json=(
                            {"experience_notes": sim_in.experience_notes}
                            if sim_in.experience_notes
                            else {}
                        ),
                    )
                )

    # Privacy & display consent controls
    if payload.show_country_publicly is not None:
        driver.show_country_publicly = payload.show_country_publicly
    if payload.show_real_name_publicly is not None:
        driver.show_real_name_publicly = payload.show_real_name_publicly
    if payload.show_stats_publicly is not None:
        driver.show_stats_publicly = payload.show_stats_publicly
    if payload.profile_display_consent is not None:
        driver.profile_display_consent = payload.profile_display_consent
        driver.consent_recorded_at = now
    if payload.stats_display_consent is not None:
        driver.stats_display_consent = payload.stats_display_consent
        driver.consent_recorded_at = now
    if payload.is_public is not None:
        # Public visibility requires explicit profile_display_consent
        driver.is_public = bool(payload.is_public and driver.profile_display_consent)
    if not driver.profile_display_consent:
        driver.is_public = False
        driver.share_discord_with_members = False
        driver.share_steam_with_members = False
    if not driver.stats_display_consent:
        driver.show_stats_publicly = False

    driver.onboarding_step = payload.step
    if payload.complete:
        if not driver.racing_name or len(driver.racing_name.strip()) < 2:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Please enter your racing name before completing onboarding.",
            )
        if driver.is_public and not driver.profile_display_consent:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Explicit profile display consent is required to publish a public profile.",
            )
        driver.onboarding_status = "completed"
        driver.onboarding_step = 5
        db.add(
            DriverNotification(
                driver_id=driver.id,
                category="onboarding",
                title="Onboarding Completed",
                message=(
                    "Your driver profile details have been saved. You can update your simulators, "
                    "privacy controls, team applications, and event registrations anytime from your Driver Portal."
                ),
                link_href="/drivers/portal",
            )
        )
    else:
        if driver.onboarding_status == "not_started":
            driver.onboarding_status = "in_progress"

    await db.commit()
    await db.refresh(driver)
    return {
        "status": "saved",
        "onboarding_status": driver.onboarding_status,
        "onboarding_step": driver.onboarding_step,
        "profile": DriverProfileSelfOut.model_validate(driver).model_dump(mode="json"),
    }


@router.patch("/profile")
async def update_driver_profile(
    payload: DriverProfileUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver_for_user(user, db)
    if payload.racing_name is not None:
        driver.racing_name = payload.racing_name.strip()
        user.display_name = driver.racing_name
    if payload.real_name is not None:
        driver.real_name = payload.real_name.strip() or None
    if payload.bio is not None:
        driver.bio = payload.bio.strip()
    if payload.country_code is not None:
        driver.country_code = payload.country_code.strip().upper()[:8]
    if payload.car_number is not None:
        driver.car_number = payload.car_number.strip()[:16] or None
    if payload.experience_level is not None:
        driver.experience_level = payload.experience_level.strip()[:64]
    if payload.preferred_classes is not None:
        driver.preferred_classes_json = [c.strip()[:48] for c in payload.preferred_classes if c.strip()]
    if payload.social_links is not None:
        driver.social_links_json = _clean_social_links(payload.social_links)
    if payload.achievements is not None:
        driver.achievements_json = [
            {
                "title": a.title.strip(),
                "simulator": a.simulator.strip(),
                "year": a.year,
                "notes": a.notes.strip(),
                "verification_status": "self_declared",
            }
            for a in payload.achievements
        ]
    if payload.discord_username is not None and not driver.discord_user_id:
        driver.discord_username = payload.discord_username.strip()[:120] or None

    await db.commit()
    await db.refresh(driver)
    return DriverProfileSelfOut.model_validate(driver)


@router.post("/avatar", status_code=status.HTTP_201_CREATED)
async def upload_driver_avatar(
    file: UploadFile = File(...),
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Validates MIME + magic bytes, preserves original upload untouched, and attaches avatar URL."""
    driver = await _get_driver_for_user(user, db)
    content = await file.read()
    safe_name, _ext = validate_upload(
        filename=file.filename or "avatar.png",
        content_type=file.content_type or "",
        content=content,
        allow_video=False,
    )

    settings = get_settings()
    upload_dir = Path(settings.media_local_root) / "drivers"
    target = upload_dir / safe_name
    in_database = settings.media_storage_backend == "database"
    if not in_database:
        upload_dir.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)

    public_url = f"/api/v1/driver/media/{safe_name}"
    asset = MediaAsset(
        filename=safe_name,
        original_filename=Path(file.filename or safe_name).name[:255],
        mime_type=(file.content_type or "image/png")[:100],
        byte_size=len(content),
        storage_path=f"database:drivers/{safe_name}" if in_database else str(target),
        payload=content if in_database else None,
        public_url=public_url,
        folder="drivers",
        alt_text=f"{driver.racing_name} uploaded photo",
        is_original_preserved=True,
        uploaded_by_user_id=user.id,
    )
    db.add(asset)
    await db.flush()

    driver.avatar_media_id = asset.id
    driver.avatar_url = public_url
    await db.commit()
    return {
        "media_id": asset.id,
        "avatar_url": public_url,
        "original_preserved": True,
    }


@router.get("/media/{filename}")
async def serve_driver_media(
    filename: str,
    user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Only the current, consented avatar is public. Private uploads remain restricted."""
    if not SAFE_FILENAME_RE.match(filename):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found.")
    driver = await db.scalar(select(DriverProfile).where(
        DriverProfile.avatar_url == f"/api/v1/driver/media/{filename}"
    ))
    if driver is None:
        raise HTTPException(status_code=404, detail="Media not found.")
    if not (user and (driver.user_id == user.id or can_preview_driver_directory(user))):
        if not (
            driver.is_public and driver.profile_display_consent and driver.approval_status == "approved"
            and (not driver.user_id or await db.scalar(select(User.is_active).where(User.id == driver.user_id)))
        ):
            raise HTTPException(status_code=404, detail="Media not found.")
    settings = get_settings()
    target = Path(settings.media_local_root) / "drivers" / filename
    if not target.is_file() and driver.avatar_media_id:
        saved = (await db.execute(select(MediaAsset.payload, MediaAsset.mime_type).where(
            MediaAsset.id == driver.avatar_media_id,
            MediaAsset.folder == "drivers",
            MediaAsset.filename == filename,
            MediaAsset.payload.is_not(None),
        ))).first()
        if saved:
            return Response(saved.payload, media_type=saved.mime_type, headers={"Cache-Control": "private, no-store"})
    if not target.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found.")
    return FileResponse(target, headers={"Cache-Control": "private, no-store"})


@router.put("/simulators", response_model=DriverSimulatorOut)
async def upsert_driver_simulator(
    payload: SimulatorUpsertRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver_for_user(user, db)
    key = payload.simulator.lower().strip()
    existing = next((s for s in driver.simulators if s.simulator.lower() == key), None)

    if existing:
        existing.in_game_name = payload.in_game_name
        existing.primary_class = payload.primary_class
        stats = dict(existing.stats_json or {})
        if payload.experience_notes is not None:
            stats["experience_notes"] = payload.experience_notes
        existing.stats_json = stats
        # Preserve admin/external verification if already verified; otherwise self_declared
        if existing.verification_status not in ("provider_verified", "admin_verified", "verified"):
            existing.verification_status = "self_declared"
            existing.verification_source = "Driver Self-Declared"
        row = existing
    else:
        row = DriverSimulatorProfile(
            driver_id=driver.id,
            simulator=key,
            in_game_name=payload.in_game_name,
            primary_class=payload.primary_class,
            verification_status="self_declared",
            verification_source="Driver Self-Declared",
            stats_json=(
                {"experience_notes": payload.experience_notes}
                if payload.experience_notes
                else {}
            ),
        )
        db.add(row)

    await db.commit()
    await db.refresh(row)
    return DriverSimulatorOut.model_validate(row)


@router.delete("/simulators/{simulator}")
async def delete_driver_simulator(
    simulator: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver_for_user(user, db)
    key = simulator.lower().strip()
    res = await db.execute(
        delete(DriverSimulatorProfile).where(
            DriverSimulatorProfile.driver_id == driver.id,
            DriverSimulatorProfile.simulator == key,
        )
    )
    if res.rowcount == 0:
        raise HTTPException(status_code=404, detail="Simulator entry not found.")
    await db.commit()
    return {"status": "removed", "simulator": key}


@router.post("/simulators/sync")
async def trigger_steam_simulator_sync(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Driver-triggered rate-limited Steam simulator reflection sync (cooldown enforced)."""
    driver = await _get_driver_for_user(user, db)
    try:
        job = await sync_driver_steam_simulators(
            db, driver, triggered_by="driver_manual", enforce_cooldown=True
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=str(exc)) from exc

    refreshed_sims = (
        await db.execute(
            select(DriverSimulatorProfile).where(DriverSimulatorProfile.driver_id == driver.id)
        )
    ).scalars().all()
    return {
        "job": {
            "id": job.id,
            "status": job.status,
            "games_detected": job.games_detected,
            "details": job.details_json,
            "error_message": job.error_message,
            "completed_at": job.completed_at.isoformat() if job.completed_at else None,
        },
        "iracing_status": iracing_adapter.get_status(),
        "simulators": [
            DriverSimulatorOut.model_validate(s).model_dump(mode="json")
            for s in refreshed_sims if is_eligible_for_directory(s, s.simulator)
        ],
    }


class NoHesiToggleRequest(BaseModel):
    enabled: bool


@router.put("/simulators/no-hesi")
async def toggle_no_hesi_activity_tag(
    payload: NoHesiToggleRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Toggles the 'no_hesi' community activity tag STRICTLY under original Assetto Corsa ('ac').
    Never creates a separate Steam app or mixes hours into ACC, LMU, or iRacing.
    """
    driver = await _get_driver_for_user(user, db)
    ac_row = next((s for s in driver.simulators if s.simulator.lower() == "ac"), None)
    if payload.enabled and (ac_row is None or not is_eligible_for_directory(ac_row, "ac")):
        raise HTTPException(status_code=400, detail="Verify Assetto Corsa before adding the No Hesi activity.")
    if ac_row is None:
        return {"simulator": "ac", "no_hesi_enabled": False}
    else:
        tags = [str(t).lower() for t in (ac_row.activity_tags_json or []) if str(t).lower() != "no_hesi"]
        if payload.enabled:
            tags.append("no_hesi")
        ac_row.activity_tags_json = tags

    await db.commit()
    await db.refresh(ac_row)
    return {
        "simulator": "ac",
        "no_hesi_enabled": "no_hesi" in (ac_row.activity_tags_json or []),
        "note": (
            "No Hesi is tracked strictly as an Assetto Corsa community activity. "
            "Directory listing requires verified Assetto Corsa ownership."
        ),
    }


class SteamUnlinkRequest(BaseModel):
    clear_stored_playtime: bool = True


@router.post("/providers/steam/unlink")
async def unlink_steam_provider(
    payload: SteamUnlinkRequest,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Remove provider data and revoke all sessions, retaining a login-only recovery digest."""
    driver = await _get_driver_for_user(user, db)
    if not is_steam_identity_verified(driver):
        raise HTTPException(status_code=409, detail="No verified Steam account to disconnect.")
    driver.steam_reconnect_hash = steam_reconnect_hash(driver.steam_id_64)
    driver.steam_profile_imported_at = None
    driver.share_steam_with_members = False
    if driver.avatar_url == driver.steam_avatar_url:
        driver.avatar_url = ""
    driver.is_public = False
    driver.steam_id_64 = None
    driver.steam_verified_at = None
    driver.steam_profile_url = None
    driver.steam_display_name = ""
    driver.steam_avatar_url = ""
    driver.steam_import_source = "unlinked"

    for s in driver.simulators:
        if s.simulator.lower() in STEAM_SIMULATOR_APPIDS:
            s.ownership_detected = False
            s.lifetime_minutes = None
            s.recent_2w_minutes = None
            s.last_played_at = None
            s.current_playing = None
            s.last_synced_at = None
            s.sync_status = "unlinked"
            if s.verification_status == "provider_verified":
                s.verification_status = "unavailable"
                s.verification_source = None

    await db.execute(delete(DriverProviderSyncJob).where(
        DriverProviderSyncJob.driver_id == driver.id, DriverProviderSyncJob.provider == "steam_library"
    ))
    user.session_version += 1
    await db.commit()
    clear_session_cookie(response)
    return {
        "status": "unlinked",
        "cleared_playtime": True,
        "message": "Steam disconnected. Sign in again with the same Steam account to restore this profile.",
    }


@router.patch("/privacy")
async def update_privacy_settings(
    payload: PrivacySettingsUpdateRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver_for_user(user, db)
    now = datetime.now(timezone.utc)

    if payload.share_steam_with_members is not None:
        driver.share_steam_with_members = payload.share_steam_with_members
        driver.consent_recorded_at = now
    if payload.share_discord_with_members is not None:
        driver.share_discord_with_members = payload.share_discord_with_members
        driver.consent_recorded_at = now
    if payload.profile_display_consent is not None:
        driver.profile_display_consent = payload.profile_display_consent
        driver.consent_recorded_at = now
    if payload.stats_display_consent is not None:
        driver.stats_display_consent = payload.stats_display_consent
        driver.consent_recorded_at = now
    if payload.show_country_publicly is not None:
        driver.show_country_publicly = payload.show_country_publicly
    if payload.show_real_name_publicly is not None:
        driver.show_real_name_publicly = payload.show_real_name_publicly
    if payload.show_stats_publicly is not None:
        driver.show_stats_publicly = bool(
            payload.show_stats_publicly and driver.stats_display_consent
        )
    if payload.is_public is not None:
        if payload.is_public and not driver.profile_display_consent:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Enable Profile Display Consent before making your profile public.",
            )
        driver.is_public = payload.is_public

    # Enforce invariant: revoking consent automatically hides public display
    if not driver.profile_display_consent:
        driver.is_public = False
        driver.share_discord_with_members = False
        driver.share_steam_with_members = False
    if not driver.stats_display_consent:
        driver.show_stats_publicly = False

    await db.commit()
    await db.refresh(driver)
    return DriverProfileSelfOut.model_validate(driver)


@router.post("/connected-accounts/discord/unlink")
async def unlink_discord_account(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver_for_user(user, db)
    driver.discord_user_id = None
    driver.discord_username = None
    driver.discord_avatar_url = ""
    driver.discord_linked_at = None
    driver.share_discord_with_members = False
    driver.discord_notify_enabled = False
    driver.discord_membership_issue = ""
    # Fail closed immediately: unlinking Discord revokes verified server-member access!
    driver.discord_server_member_verified = False
    driver.discord_server_verified_at = None
    await db.commit()
    return {"status": "unlinked", "message": "Discord account details removed from your profile."}


@router.post("/connected-accounts/discord/verify-membership")
async def driver_verify_own_discord_membership(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Allows a Steam-authenticated driver who linked Discord OAuth and joined the official
    ASRT Discord server to request live membership verification via the official ASRT Discord bot.
    Fails closed honestly if bot credentials are unconfigured or the user is not in the server.
    """
    from app.services.discord_bot import verify_driver_membership_and_sync_roles

    driver = await _get_driver_for_user(user, db)
    return await verify_driver_membership_and_sync_roles(db, driver)


@router.post("/team-requests", response_model=TeamMembershipRequestOut, status_code=status.HTTP_201_CREATED)
async def submit_team_membership_request(
    payload: TeamMembershipRequestCreate,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver_for_user(user, db)
    existing_pending = (
        await db.execute(
            select(TeamMembershipRequest).where(
                TeamMembershipRequest.driver_id == driver.id,
                TeamMembershipRequest.status == "pending",
            )
        )
    ).scalar_one_or_none()
    if existing_pending is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="You already have a pending team membership request under review.",
        )

    req = TeamMembershipRequest(
        driver_id=driver.id,
        team_name=payload.team_name.strip(),
        requested_simulators_json=[s.lower().strip() for s in payload.requested_simulators if s.strip()],
        preferred_role=payload.preferred_role.strip(),
        motivation=payload.motivation.strip(),
        status="pending",
    )
    db.add(req)
    db.add(
        DriverNotification(
            driver_id=driver.id,
            category="team",
            title=f"{req.team_name} Application Submitted",
            message="Your team membership request has been queued for review by ASRT staff.",
            link_href="/drivers/portal#team",
        )
    )
    await db.commit()
    await db.refresh(req)
    return TeamMembershipRequestOut.model_validate(req)


@router.post("/team-requests/{request_id}/withdraw")
async def withdraw_team_request(
    request_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver_for_user(user, db)
    req = (
        await db.execute(
            select(TeamMembershipRequest).where(
                TeamMembershipRequest.id == request_id,
                TeamMembershipRequest.driver_id == driver.id,
            )
        )
    ).scalar_one_or_none()
    if req is None or req.status != "pending":
        raise HTTPException(status_code=404, detail="Pending team request not found.")
    req.status = "withdrawn"
    await db.commit()
    return {"status": "withdrawn", "id": req.id}


@router.post("/events/{event_id}/register", status_code=status.HTTP_201_CREATED)
async def register_for_event(
    event_id: str,
    payload: EventRegistrationRequest,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    evt = await lock_racing_event(db, event_id)
    driver = await _get_driver_for_user(user, db)
    now = datetime.now(timezone.utc)
    if evt is None or evt.effective_status_at(now) != "registration_open":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Event is not currently open for registration.",
        )

    existing = (
        await db.execute(
            select(EventEntry).where(
                EventEntry.event_id == evt.id,
                EventEntry.driver_id == driver.id,
                EventEntry.status != "withdrawn",
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "You are already on the waitlist for this event."
                if existing.status == "waitlist"
                else "You are already registered for this event."
            ),
        )

    block_reason = racing_registration_block_reason(evt, user, driver, now=now)
    if block_reason is not None:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=block_reason)

    entry_status = "registered"
    if evt.max_entries is not None:
        active_count = (
            await db.execute(
                select(func.count(EventEntry.id)).where(
                    EventEntry.event_id == evt.id,
                    EventEntry.status.in_(SEATED_ENTRY_STATUSES),
                )
            )
        ).scalar_one() or 0
        if active_count >= evt.max_entries:
            entry_status = "waitlist"

    entry = EventEntry(
        event_id=evt.id,
        driver_id=driver.id,
        car_number=payload.car_number or driver.car_number,
        car_model=payload.car_model,
        team_name=payload.team_name or ("Sim Shepherds" if driver.is_sim_shepherd else None),
        status=entry_status,
    )
    db.add(entry)
    await db.flush()
    await race_notice(
        db, evt, [driver.id], audience=entry_status, key=entry.id,
        title=f"Event Registration: {evt.title}"[:180],
        message=(
            f"You've joined the waitlist for {evt.title}."
            if entry_status == "waitlist"
            else f"You're registered for {evt.title}."
        ),
    )
    await db.commit()
    await db.refresh(entry)
    return {"entry_id": entry.id, "event_id": evt.id, "status": entry.status}


@router.delete("/events/{event_id}/register")
async def withdraw_from_event(
    event_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    await lock_racing_event(db, event_id)
    driver = await _get_driver_for_user(user, db)
    entry = (
        await db.execute(
            select(EventEntry).where(
                EventEntry.event_id == event_id,
                EventEntry.driver_id == driver.id,
                EventEntry.status != "withdrawn",
            )
            .with_for_update()
        )
    ).scalar_one_or_none()
    if entry is None:
        raise HTTPException(status_code=404, detail="Active event registration not found.")
    entry.status = "withdrawn"
    await db.commit()
    return {"status": "withdrawn", "event_id": event_id}


@router.post("/notifications/{notification_id}/read")
async def mark_notification_read(
    notification_id: str,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver_for_user(user, db)
    notif = (
        await db.execute(
            select(DriverNotification).where(
                DriverNotification.id == notification_id,
                DriverNotification.driver_id == driver.id,
            )
        )
    ).scalar_one_or_none()
    if notif is None:
        raise HTTPException(status_code=404, detail="Notification not found.")
    if notif.category == "social":
        access = evaluate_access_context(user, driver, allow_staff_preview=False)
        if access.state != "verified_member":
            raise HTTPException(status_code=404, detail="Notification not found.")
    notif.is_read = True
    notif.read_at = datetime.now(timezone.utc)
    await db.commit()
    return {"status": "read", "id": notif.id}


@router.post("/notifications/read-all")
async def mark_all_notifications_read(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    driver = await _get_driver_for_user(user, db)
    now = datetime.now(timezone.utc)
    social_access = evaluate_access_context(user, driver, allow_staff_preview=False).state == "verified_member"
    for n in driver.notifications:
        if not n.is_read and (social_access or n.category != "social"):
            n.is_read = True
            n.read_at = now
    await db.commit()
    return {"status": "all_read"}


@router.get("/export")
async def export_driver_personal_data(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """Exports all personal ASRT driver data in portable JSON format."""
    driver = await _get_driver_for_user(user, db)
    social_access = evaluate_access_context(user, driver, allow_staff_preview=False).state == "verified_member"
    entries = (
        await db.execute(select(EventEntry).where(EventEntry.driver_id == driver.id))
    ).scalars().all()
    results = (
        await db.execute(select(RaceResult).where(RaceResult.driver_id == driver.id))
    ).scalars().all()

    sub = await db.scalar(select(NewsletterSubscriber).where(NewsletterSubscriber.linked_driver_id == driver.id))
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "email_preferences": {
            "email": sub.email, "community": sub.subscribed_community_events,
            "pit_shop": sub.subscribed_pit_shop, "consent_recorded_at": sub.consent_timestamp,
        } if sub else None,
        "account": {
            "user_id": user.id,
            "display_name": user.display_name,
            "role": user.role,
            "created_at": user.created_at.isoformat(),
            "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        },
        "driver_profile": DriverProfileSelfOut.model_validate(driver).model_dump(mode="json"),
        "simulators": [
            DriverSimulatorOut.model_validate(s).model_dump(mode="json")
            for s in driver.simulators
        ],
        "team_requests": [
            TeamMembershipRequestOut.model_validate(t).model_dump(mode="json")
            for t in driver.team_requests
        ],
        "event_entries": [
            {
                "id": e.id,
                "event_id": e.event_id,
                "car_number": e.car_number,
                "car_model": e.car_model,
                "status": e.status,
                "created_at": e.created_at.isoformat(),
            }
            for e in entries
        ],
        "race_results": [
            {
                "id": r.id,
                "event_id": r.event_id,
                "position": r.position,
                "laps_completed": r.laps_completed,
                "points_awarded": r.points_awarded,
                "status_flag": r.status_flag,
            }
            for r in results
        ],
        "notifications": [
            DriverNotificationOut.model_validate(n).model_dump(mode="json")
            for n in driver.notifications if social_access or n.category != "social"
        ],
    }


@router.post("/account/delete")
async def delete_driver_account(
    payload: AccountDeleteRequest,
    response: Response,
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Confirmed account deletion & anonymization workflow.
    Immediately removes public visibility, clears personal fields, deactivates login, and clears cookie.
    """
    if payload.confirm_phrase.strip() != "DELETE MY ACCOUNT":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Confirmation phrase must match 'DELETE MY ACCOUNT' exactly.",
        )

    driver = await _get_driver_for_user(user, db)
    driver.is_public = False
    driver.profile_display_consent = False
    driver.stats_display_consent = False
    driver.share_discord_with_members = False
    driver.share_steam_with_members = False
    driver.discord_notify_enabled = False
    driver.discord_membership_issue = ""
    driver.steam_reconnect_hash = None
    driver.steam_verified_at = None
    driver.steam_profile_imported_at = None
    driver.steam_import_source = ""
    driver.avatar_media_id = None
    driver.approved_portrait_media_id = None
    driver.car_number = None
    driver.slug = f"deleted-{driver.id}"
    await db.execute(delete(DriverEmailChallenge).where(DriverEmailChallenge.driver_id == driver.id))
    await db.execute(delete(NewsletterSubscriber).where(NewsletterSubscriber.linked_driver_id == driver.id))
    await db.execute(delete(DriverSimulatorProfile).where(DriverSimulatorProfile.driver_id == driver.id))
    await db.execute(delete(DriverProviderSyncJob).where(DriverProviderSyncJob.driver_id == driver.id))
    driver.is_featured = False
    driver.is_sim_shepherd = False
    driver.sim_shepherd_role = None
    driver.experience_level = ""
    driver.preferred_classes_json = []
    driver.approval_notes = ""
    driver.show_stats_publicly = False
    driver.show_country_publicly = False
    driver.show_real_name_publicly = False
    driver.real_name = None
    driver.bio = ""
    driver.country_code = ""
    driver.social_links_json = {}
    driver.achievements_json = []
    driver.discord_user_id = None
    driver.discord_username = None
    driver.discord_avatar_url = ""
    driver.discord_linked_at = None
    driver.discord_server_member_verified = False
    driver.discord_server_verified_at = None
    driver.steam_id_64 = None
    driver.steam_profile_url = None
    driver.steam_display_name = ""
    driver.steam_avatar_url = ""
    driver.avatar_url = ""
    driver.approved_portrait_url = ""
    driver.racing_name = f"Deleted Driver {driver.id[:6]}"
    driver.approval_status = "rejected"
    user.is_active = False
    user.session_version += 1
    user.display_name = driver.racing_name

    await db.commit()
    clear_session_cookie(response)
    return {
        "status": "deleted",
        "message": "Your ASRT driver account has been deactivated and anonymized.",
    }
