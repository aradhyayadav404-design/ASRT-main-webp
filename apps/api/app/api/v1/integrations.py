from datetime import datetime, timezone
import hashlib
import hmac
import secrets
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field, HttpUrl
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.config import get_settings
from app.core.security import (
    bearer_scheme,
    generate_service_token,
    hash_service_token,
    require_roles,
)
from app.models.integrations import WebhookEndpoint
from app.models.racing import RacingEvent, racing_time_utc
from app.models.users import AdminAuditLog, ApiServiceToken, User
from app.schemas.auth import ServiceTokenCreateRequest, ServiceTokenCreateResponse

router = APIRouter(prefix="/integrations", tags=["Future ARC Bot & AI Integrations"])

SUPPORTED_WEBHOOK_EVENTS = [
    "driver.approved",
    "driver.verified",
    "driver.discord_linked",
    "event.announced",
    "event.registration_opened",
    "event.registration_confirmed",
    "event.reminder",
    "results.published",
    "news.published",
    "partner.published",
    "sponsor.published",
    "staff.notified",
]


def sign_webhook_payload(secret: str, body_bytes: bytes) -> str:
    """Computes HMAC-SHA256 signature for outbound ARC/AI webhook verification."""
    digest = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def verify_webhook_signature(secret: str, body_bytes: bytes, signature_header: str) -> bool:
    expected = sign_webhook_payload(secret, body_bytes)
    return hmac.compare_digest(expected, signature_header)


def require_service_token(required_scope: str):
    """Authenticates independent services (ARC bot, AI services) using scoped SHA-256 tokens."""

    async def _guard(
        credentials: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
        db: AsyncSession = Depends(get_db),
    ) -> ApiServiceToken:
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Service token required.",
            )
        token_hash = hash_service_token(credentials.credentials)
        result = await db.execute(
            select(ApiServiceToken).where(
                ApiServiceToken.token_hash == token_hash,
                ApiServiceToken.is_active.is_(True),
            )
        )
        record = result.scalar_one_or_none()
        if record is None:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or revoked service token.",
            )
        if record.expires_at and racing_time_utc(record.expires_at) <= datetime.now(timezone.utc):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Service token has expired.",
            )
        if record.service_type != "arc_bot":
            raise HTTPException(status_code=403, detail="An ARC service credential is required.")
        if required_scope not in (record.scopes_json or []):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Service token missing required scope '{required_scope}'.",
            )
        record.last_used_at = datetime.now(timezone.utc)
        await db.commit()
        return record

    return _guard


@router.delete("/admin/service-tokens/{token_id}")
async def revoke_service_token(token_id: str, db: AsyncSession = Depends(get_db),
                               owner: User = Depends(require_roles("owner"))):
    record = await db.get(ApiServiceToken, token_id)
    if record is None:
        raise HTTPException(404, "Service token not found.")
    record.is_active = False
    db.add(AdminAuditLog(actor_user_id=owner.id, action="integrations.service_token.revoke",
                         resource_type="api_service_token", resource_id=record.id))
    await db.commit()
    return {"revoked": True}


@router.get("/arc/members/{discord_user_id}")
async def arc_linked_member(
    discord_user_id: str,
    service: ApiServiceToken = Depends(require_service_token("drivers:read")),
    db: AsyncSession = Depends(get_db),
):
    from app.core.access_policy import evaluate_access_context, get_discord_membership_verification
    from app.models.drivers import DriverProfile

    pair = (await db.execute(select(DriverProfile, User).join(User, DriverProfile.user_id == User.id)
                            .where(DriverProfile.discord_user_id == discord_user_id, User.is_active.is_(True)))).first()
    if not pair:
        raise HTTPException(404, "No active linked driver.")
    driver, user = pair
    access = evaluate_access_context(user, driver, allow_staff_preview=False)
    membership = get_discord_membership_verification(driver, get_settings().discord_membership_verification_ttl_hours)
    db.add(AdminAuditLog(action="arc.member.read", resource_type="driver_profile", resource_id=driver.id,
                         metadata_json={"service": service.id}))
    await db.commit()
    return {"driver_id": driver.id, "access": access.state, "membership": membership.status,
            "expires_at": membership.expires_at, "onboarding": driver.onboarding_status,
            "sim_shepherd": driver.is_sim_shepherd and access.state == "verified_member"}


@router.get("/arc/events/{event_id}/registrations")
async def arc_registration_summary(
    event_id: str,
    service: ApiServiceToken = Depends(require_service_token("registrations:read")),
    db: AsyncSession = Depends(get_db),
):
    from sqlalchemy import func
    from app.models.racing import EventEntry

    event = await db.get(RacingEvent, event_id)
    if not event or event.status == "draft":
        raise HTTPException(404, "Event not found.")
    statuses = await db.execute(select(EventEntry.status, func.count())
                                 .where(EventEntry.event_id == event.id, EventEntry.status != "withdrawn")
                                 .group_by(EventEntry.status))
    db.add(AdminAuditLog(action="arc.registrations.read", resource_type="racing_event", resource_id=event.id,
                         metadata_json={"service": service.id}))
    await db.commit()
    # Only delivery jobs may expose a consenting recipient's Discord destination.
    return {"event_id": event.id, "counts": dict(statuses.all()), "capacity": event.max_entries}


class WebhookEndpointCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    target_url: HttpUrl
    subscribed_events: list[str] = Field(min_length=1)


@router.get("/status")
async def integration_status():
    return {
        "website_independent_of_arc": True,
        "arc_bot_integration_ready": True,
        "ai_services_modular_interface_ready": True,
        "supported_webhook_events": SUPPORTED_WEBHOOK_EVENTS,
    }


@router.post(
    "/admin/service-tokens",
    response_model=ServiceTokenCreateResponse,
    status_code=status.HTTP_201_CREATED,
)
async def create_service_token(
    payload: ServiceTokenCreateRequest,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner")),
):
    raw_token, prefix, token_hash = generate_service_token()
    record = ApiServiceToken(
        name=payload.name,
        service_type=payload.service_type,
        token_prefix=prefix,
        token_hash=token_hash,
        scopes_json=payload.scopes,
        is_active=True,
        created_by_user_id=current_user.id,
    )
    db.add(record)
    await db.flush()

    db.add(
        AdminAuditLog(
            actor_user_id=current_user.id,
            action="integrations.service_token.create",
            resource_type="api_service_token",
            resource_id=record.id,
            metadata_json={"name": payload.name, "service_type": payload.service_type},
            ip_address=request.client.host if request.client else None,
        )
    )
    await db.commit()
    return ServiceTokenCreateResponse(
        id=record.id,
        name=record.name,
        token_prefix=prefix,
        raw_token=raw_token,
        scopes=record.scopes_json,
    )


@router.post("/admin/webhooks", status_code=status.HTTP_201_CREATED)
async def register_webhook_endpoint(
    payload: WebhookEndpointCreate,
    request: Request,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(require_roles("owner", "admin")),
):
    invalid_events = [e for e in payload.subscribed_events if e not in SUPPORTED_WEBHOOK_EVENTS]
    if invalid_events:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Unsupported webhook events: {', '.join(invalid_events)}",
        )

    signing_secret = f"whsec_{secrets.token_urlsafe(32)}"
    endpoint = WebhookEndpoint(
        name=payload.name,
        target_url=str(payload.target_url),
        secret_hash=hash_service_token(signing_secret),
        subscribed_events_json=payload.subscribed_events,
        is_active=True,
    )
    db.add(endpoint)
    await db.flush()

    db.add(
        AdminAuditLog(
            actor_user_id=current_user.id,
            action="integrations.webhook.create",
            resource_type="webhook_endpoint",
            resource_id=endpoint.id,
            metadata_json={"name": payload.name, "events": payload.subscribed_events},
            ip_address=request.client.host if request.client else None,
        )
    )
    await db.commit()
    return {
        "id": endpoint.id,
        "name": endpoint.name,
        "target_url": endpoint.target_url,
        "subscribed_events": endpoint.subscribed_events_json,
        "signing_secret": signing_secret,
        "warning": "Store this webhook signing secret securely now. It will not be shown again.",
    }


@router.get("/arc/ping")
async def arc_service_ping(
    service: ApiServiceToken = Depends(require_service_token("events:read")),
):
    """Scoped health check verifying independent ARC Discord Bot API connectivity."""
    return {
        "status": "authenticated",
        "service_name": service.name,
        "service_type": service.service_type,
        "website_independent": True,
    }


@router.get("/arc/events")
async def arc_upcoming_events(
    _service: ApiServiceToken = Depends(require_service_token("events:read")),
    db: AsyncSession = Depends(get_db),
):
    """Scoped upcoming events feed for future ARC Discord Bot event announcements & reminders."""
    now = datetime.now(timezone.utc)
    res = await db.execute(
        select(RacingEvent)
        .where(RacingEvent.active_at(now))
        .order_by(RacingEvent.starts_at.asc())
        .limit(20)
    )
    events = res.scalars().all()
    return {
        "count": len(events),
        "events": [
            {
                "id": e.id,
                "slug": e.slug,
                "title": e.title,
                "simulator": e.simulator,
                "status": e.effective_status_at(now),
                "eligibility": e.eligibility,
                "registration_closes_at": racing_time_utc(e.registration_closes_at),
                "max_entries": e.max_entries,
                "starts_at": racing_time_utc(e.starts_at),
            }
            for e in events
        ],
    }


class ArcDiscordMembershipVerifyRequest(BaseModel):
    guild_id: str | None = Field(default=None, max_length=64)
    discord_user_id: str = Field(min_length=10, max_length=64)
    is_server_member: bool


@router.post("/arc/discord-membership")
async def arc_verify_discord_server_membership(
    payload: ArcDiscordMembershipVerifyRequest,
    _service: ApiServiceToken = Depends(require_service_token("drivers:verify")),
    db: AsyncSession = Depends(get_db),
):
    """
    Authorised ARC Discord Bot endpoint to verify whether a driver's linked Discord ID
    is genuinely a member of the official ASRT Discord server.
    """
    from app.models.drivers import DriverProfile

    driver = (
        await db.execute(
            select(DriverProfile).where(
                DriverProfile.discord_user_id == payload.discord_user_id.strip()
            )
        )
    ).scalar_one_or_none()
    if driver is None:
        raise HTTPException(status_code=404, detail="No ASRT driver linked to this Discord user ID.")

    cfg = get_settings()
    if cfg.is_production and not cfg.discord_guild_id.strip():
        raise HTTPException(503, "Official Discord server is not configured.")
    if cfg.discord_guild_id.strip() and payload.guild_id != cfg.discord_guild_id.strip():
        raise HTTPException(403, "Provide the configured guild_id.")
    db.add(AdminAuditLog(action="arc.membership.verify", resource_type="driver_profile",
                         resource_id=driver.id, metadata_json={"service": _service.id, "member": payload.is_server_member}))
    driver.discord_server_member_verified = payload.is_server_member
    driver.discord_membership_issue = "" if payload.is_server_member else "revoked"
    driver.discord_server_verified_at = datetime.now(timezone.utc) if payload.is_server_member else None
    await db.commit()
    return {
        "driver_id": driver.id,
        "discord_user_id": driver.discord_user_id,
        "discord_server_member_verified": driver.discord_server_member_verified,
    }


class ArcDiscordEventRequest(BaseModel):
    event_type: str = Field(pattern=r"^(member_join|member_leave|member_rejoin|member_role_update)$")
    guild_id: str = Field(min_length=10, max_length=64)
    discord_user_id: str = Field(min_length=10, max_length=64)
    discord_username: str = Field(default="", max_length=120)
    role_ids: list[str] = Field(default_factory=list)


@router.post("/arc/discord-event")
async def arc_handle_discord_guild_event(
    payload: ArcDiscordEventRequest,
    _service: ApiServiceToken = Depends(require_service_token("drivers:verify")),
    db: AsyncSession = Depends(get_db),
):
    """
    Event-driven ARC Discord Bot webhook handler for member_join, member_leave, member_rejoin,
    and member_role_update. Strictly verifies configured guild_id when set, revokes access
    immediately on leave, and refreshes verification timestamp on join/rejoin/role update.
    """
    from app.core.config import get_settings
    from app.models.drivers import DriverProfile
    from app.services.discord_bot import get_or_create_integration_state

    settings = get_settings()
    configured_guild = settings.discord_guild_id.strip()
    if settings.is_production and not configured_guild:
        raise HTTPException(503, "Official Discord server is not configured.")
    if configured_guild and payload.guild_id.strip() != configured_guild:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Event guild_id does not match the configured official ASRT Discord server.",
        )

    state = await get_or_create_integration_state(db)
    now = datetime.now(timezone.utc)
    state.last_sync_at = now
    state.status = "healthy"
    state.last_error = ""
    state.consecutive_failures = 0

    driver = (
        await db.execute(
            select(DriverProfile).where(
                DriverProfile.discord_user_id == payload.discord_user_id.strip()
            )
        )
    ).scalar_one_or_none()

    if driver is None:
        await db.commit()
        return {
            "processed": True,
            "matched_driver": False,
            "event_type": payload.event_type,
        }

    db.add(AdminAuditLog(action="arc." + payload.event_type, resource_type="driver_profile",
                         resource_id=driver.id, metadata_json={"service": _service.id}))
    if payload.discord_username.strip():
        driver.discord_username = payload.discord_username.strip()

    if payload.event_type == "member_leave":
        driver.discord_server_member_verified = False
        driver.discord_membership_issue = "revoked"
        driver.discord_server_verified_at = None
    elif payload.event_type in ("member_join", "member_rejoin", "member_role_update"):
        driver.discord_server_member_verified = True
        driver.discord_membership_issue = ""
        driver.discord_server_verified_at = now

    await db.commit()
    return {
        "processed": True,
        "matched_driver": True,
        "driver_id": driver.id,
        "event_type": payload.event_type,
        "discord_server_member_verified": driver.discord_server_member_verified,
        "verified_at": (
            driver.discord_server_verified_at.isoformat()
            if driver.discord_server_verified_at
            else None
        ),
    }


class DiscordRoleMappingUpdateRequest(BaseModel):
    discord_role_id: Optional[str] = Field(default=None, max_length=64)
    assignment_mode: Optional[str] = Field(
        default=None, pattern=r"^(automatic|approval_required|staff_only)$"
    )
    auto_assign_on_verify: Optional[bool] = None
    description: Optional[str] = Field(default=None, max_length=320)
    is_active: Optional[bool] = None


class DiscordInviteCheckRequest(BaseModel):
    invite_url: Optional[str] = Field(default=None, max_length=512)


@router.get("/admin/discord/status")
async def admin_get_discord_integration_status(
    _admin: User = Depends(require_roles("owner", "admin")),
    db: AsyncSession = Depends(get_db),
):
    """Returns truthful Discord OAuth, Bot, Guild, Invite, and Role Mapping configuration health."""
    from app.core.config import get_settings
    from app.models.cms import BrandSettings
    from app.models.integrations import DiscordRoleMapping
    from app.services.discord_bot import get_or_create_integration_state

    settings = get_settings()
    state = await get_or_create_integration_state(db)
    brand = (
        await db.execute(select(BrandSettings).where(BrandSettings.singleton_key == "primary"))
    ).scalar_one_or_none()
    roles = (
        await db.execute(select(DiscordRoleMapping).order_by(DiscordRoleMapping.sort_order.asc()))
    ).scalars().all()
    await db.commit()

    bot_configured = bool(settings.discord_bot_token.strip() and settings.discord_guild_id.strip())
    oauth_configured = bool(
        settings.discord_client_id.strip() and settings.discord_client_secret.strip()
    )
    return {
        "application_id_configured": bool(settings.discord_application_id.strip()),
        "oauth_configured": oauth_configured,
        "bot_token_configured": bool(settings.discord_bot_token.strip()),
        "guild_id_configured": bool(settings.discord_guild_id.strip()),
        "guild_id": settings.discord_guild_id.strip() or state.guild_id,
        "bot_ready_for_live_verification": bot_configured,
        "canonical_invite_url": brand.discord_invite_url if brand else "",
        "state": {
            "status": state.status if bot_configured else "unconfigured",
            "guild_name": state.guild_name,
            "bot_username": state.bot_username,
            "bot_top_role_position": state.bot_top_role_position,
            "last_verified_at": state.last_verified_at.isoformat() if state.last_verified_at else None,
            "last_sync_at": state.last_sync_at.isoformat() if state.last_sync_at else None,
            "last_error": state.last_error,
            "consecutive_failures": state.consecutive_failures,
        },
        "role_mappings": [
            {
                "id": r.id,
                "role_key": r.role_key,
                "display_name": r.display_name,
                "discord_role_id": r.discord_role_id,
                "assignment_mode": r.assignment_mode,
                "auto_assign_on_verify": r.auto_assign_on_verify,
                "description": r.description,
                "is_active": r.is_active,
            }
            for r in roles
        ],
    }


@router.post("/admin/discord/test-connection")
async def admin_test_discord_bot_connection(
    request: Request,
    current_user: User = Depends(require_roles("owner", "admin")),
    db: AsyncSession = Depends(get_db),
):
    """Tests configured Discord Bot token & Guild ID via official Discord REST API v10."""
    from app.services.discord_bot import verify_guild_and_bot_health

    result = await verify_guild_and_bot_health(db)
    db.add(
        AdminAuditLog(
            actor_user_id=current_user.id,
            action="integrations.discord.test_connection",
            resource_type="discord_integration_state",
            resource_id="primary",
            metadata_json={"status": result.get("status")},
            ip_address=request.client.host if request.client else None,
        )
    )
    await db.commit()
    return result


@router.post("/admin/discord/check-invite")
async def admin_check_discord_invite(
    payload: DiscordInviteCheckRequest,
    _admin: User = Depends(require_roles("owner", "admin")),
    db: AsyncSession = Depends(get_db),
):
    """Validates invite format and checks official Discord Invite API metadata honestly."""
    from app.models.cms import BrandSettings
    from app.services.discord_bot import check_discord_invite_status

    url = (payload.invite_url or "").strip()
    if not url:
        brand = (
            await db.execute(select(BrandSettings).where(BrandSettings.singleton_key == "primary"))
        ).scalar_one_or_none()
        url = brand.discord_invite_url if brand else ""
    return await check_discord_invite_status(url)


@router.patch("/admin/discord/roles/{role_id}")
async def admin_update_discord_role_mapping(
    role_id: str,
    payload: DiscordRoleMappingUpdateRequest,
    request: Request,
    current_user: User = Depends(require_roles("owner", "admin")),
    db: AsyncSession = Depends(get_db),
):
    """
    Updates a centrally managed Discord role mapping.
    SECURITY GUARD: Privileged staff roles (owner/admin/administrator/moderator/steward)
    or staff_only mappings can NEVER be set to automatic or auto_assign_on_verify=True.
    """
    from app.models.integrations import DiscordRoleMapping
    from app.services.discord_bot import SNOWFLAKE_RE, is_privileged_role_key

    role = (
        await db.execute(select(DiscordRoleMapping).where(DiscordRoleMapping.id == role_id))
    ).scalar_one_or_none()
    if role is None:
        raise HTTPException(status_code=404, detail="Discord role mapping not found.")

    target_mode = payload.assignment_mode if payload.assignment_mode is not None else role.assignment_mode
    target_auto = (
        payload.auto_assign_on_verify
        if payload.auto_assign_on_verify is not None
        else role.auto_assign_on_verify
    )

    if is_privileged_role_key(role.role_key):
        if target_mode != "staff_only" or target_auto is True:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=(
                    f"Role '{role.display_name}' is a privileged staff role and can NEVER be "
                    "assigned automatically. It must remain 'staff_only' with auto-assign disabled."
                ),
            )
    if target_mode != "automatic" and target_auto is True:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only roles with assignment_mode='automatic' may enable auto_assign_on_verify.",
        )

    if payload.discord_role_id is not None:
        cleaned_rid = payload.discord_role_id.strip()
        if cleaned_rid and not SNOWFLAKE_RE.match(cleaned_rid):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Discord Role ID must be a valid 17-20 digit numeric Discord Snowflake ID (or empty).",
            )
        role.discord_role_id = cleaned_rid

    role.assignment_mode = target_mode
    role.auto_assign_on_verify = target_auto
    if payload.description is not None:
        role.description = payload.description.strip()
    if payload.is_active is not None:
        role.is_active = payload.is_active

    db.add(
        AdminAuditLog(
            actor_user_id=current_user.id,
            action="integrations.discord.role_mapping.update",
            resource_type="discord_role_mapping",
            resource_id=role.id,
            metadata_json={
                "role_key": role.role_key,
                "assignment_mode": role.assignment_mode,
                "auto_assign_on_verify": role.auto_assign_on_verify,
                "has_role_id": bool(role.discord_role_id),
            },
            ip_address=request.client.host if request.client else None,
        )
    )
    await db.commit()
    await db.refresh(role)
    return {
        "id": role.id,
        "role_key": role.role_key,
        "display_name": role.display_name,
        "discord_role_id": role.discord_role_id,
        "assignment_mode": role.assignment_mode,
        "auto_assign_on_verify": role.auto_assign_on_verify,
        "description": role.description,
        "is_active": role.is_active,
    }


@router.post("/admin/discord/verify-driver/{driver_id}")
async def admin_verify_driver_discord_membership(
    driver_id: str,
    request: Request,
    current_user: User = Depends(require_roles("owner", "admin")),
    db: AsyncSession = Depends(get_db),
):
    """Triggers official Discord Bot API membership check & safe automatic role sync for one driver."""
    from app.models.drivers import DriverProfile
    from app.services.discord_bot import verify_driver_membership_and_sync_roles

    driver = (
        await db.execute(select(DriverProfile).where(DriverProfile.id == driver_id))
    ).scalar_one_or_none()
    if driver is None:
        raise HTTPException(status_code=404, detail="Driver profile not found.")

    result = await verify_driver_membership_and_sync_roles(db, driver)
    db.add(
        AdminAuditLog(
            actor_user_id=current_user.id,
            action="integrations.discord.verify_driver",
            resource_type="driver_profile",
            resource_id=driver.id,
            metadata_json={"status": result.get("status"), "roles_assigned": result.get("roles_assigned")},
            ip_address=request.client.host if request.client else None,
        )
    )
    await db.commit()
    return result


@router.post("/admin/discord/resync-all")
async def admin_resync_all_discord_members(
    request: Request,
    current_user: User = Depends(require_roles("owner", "admin")),
    db: AsyncSession = Depends(get_db),
):
    """Safe retry batch re-verification for all drivers with a linked Discord account."""
    from app.models.drivers import DriverProfile
    from app.services.discord_bot import verify_driver_membership_and_sync_roles

    linked_drivers = (
        await db.execute(
            select(DriverProfile).where(DriverProfile.discord_user_id.is_not(None)).limit(100)
        )
    ).scalars().all()
    results = []
    for drv in linked_drivers:
        res = await verify_driver_membership_and_sync_roles(db, drv)
        results.append({"driver_id": drv.id, "racing_name": drv.racing_name, "status": res["status"]})
        if res["status"] == "bot_unconfigured":
            break

    db.add(
        AdminAuditLog(
            actor_user_id=current_user.id,
            action="integrations.discord.resync_all",
            resource_type="discord_integration_state",
            resource_id="primary",
            metadata_json={"processed": len(results)},
            ip_address=request.client.host if request.client else None,
        )
    )
    await db.commit()
    return {"processed": len(results), "results": results}


@router.get("/discord/community-stats")
async def public_discord_community_stats(
    db: AsyncSession = Depends(get_db),
):
    """
    Public, cached (5 min) genuine ASRT Discord server community metrics.
    Clearly distinguishes total server members vs currently online presence.
    Never exposes bot tokens and never returns fabricated fallback counts.
    """
    from app.services.discord_bot import fetch_discord_community_stats

    return await fetch_discord_community_stats(db)


@router.post("/admin/discord/sync-sim-shepherds")
async def admin_sync_sim_shepherds_from_discord(
    request: Request,
    current_user: User = Depends(require_roles("owner", "admin")),
    db: AsyncSession = Depends(get_db),
):
    """Synchronises Sim Shepherds roster strictly from approved drivers + Discord Bot role API."""
    from app.services.discord_bot import sync_sim_shepherds_from_discord

    result = await sync_sim_shepherds_from_discord(db)
    db.add(
        AdminAuditLog(
            actor_user_id=current_user.id,
            action="integrations.discord.sync_sim_shepherds",
            resource_type="discord_integration_state",
            resource_id="primary",
            metadata_json={
                "status": result.get("status"),
                "checked": result.get("checked"),
                "promoted": result.get("promoted"),
                "removed": result.get("removed"),
            },
            ip_address=request.client.host if request.client else None,
        )
    )
    await db.commit()
    return result
