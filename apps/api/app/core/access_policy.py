"""
Central Three-State Access Policy & Global Pit Shop Visibility Enforcement.

Single authoritative backend policy (never scattered frontend-only checks):

  STATE A — "guest"
    Not signed into Steam (unauthenticated).
    - Allowed: Home, Sim Shepherds, Partners, Collaborators, Sponsors, News, Racing,
      Get in Touch, Discord invite, Steam sign-in, and ASRT.co PIT SHOP when enabled.
    - Denied: ACC / LMU / iRacing / AC / No Hesi driver directories, member driver discovery,
      other drivers' profiles & statistics, private community features.

  STATE B — "steam_only"
    Steam-authenticated, but ASRT Discord server membership is NOT verified
    (even if Discord OAuth account linking has been completed!).
    - Allowed: Public pages + own Driver Portal & own profile management.
    - Denied: All 5 simulator/activity directories, member driver discovery,
      other drivers' profiles/statistics, Friends and private messaging.

  STATE C — "verified_member"
    Steam-authenticated AND actual ASRT Discord server membership verified via authorised
    ARC bot/server-membership integration.
    - Allowed: All eligible simulator directories, member driver discovery & profiles.
    - Allowed: Friends and private messaging. Staff preview applies only where enabled.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db
from app.core.security import get_optional_current_user
from app.models.cms import BrandSettings
from app.models.drivers import DriverProfile
from app.models.users import User

AccessState = Literal["guest", "steam_only", "verified_member"]


@dataclass(frozen=True)
class AccessContext:
    state: AccessState
    user: User | None
    driver: DriverProfile | None
    is_staff: bool
    verification_stale: bool = False


@dataclass(frozen=True)
class DiscordMembershipVerification:
    status: Literal["not_connected", "verification_required", "verified", "expired", "not_in_server", "unavailable", "revoked"]
    verified_at: datetime | None = None
    expires_at: datetime | None = None


def provider_time_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    # SQLite drops timezone information from timestamps stored in UTC.
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def is_steam_identity_verified(driver: DriverProfile) -> bool:
    return bool(
        (driver.steam_id_64 or "").strip()
        and driver.steam_verified_at is not None
        and driver.steam_import_source != "simulated_local_test"
    )


def get_discord_membership_verification(
    driver: DriverProfile,
    ttl_hours: int,
    *,
    now: datetime | None = None,
) -> DiscordMembershipVerification:
    if not (driver.discord_user_id or "").strip():
        return DiscordMembershipVerification("not_connected")
    verified_at = provider_time_utc(driver.discord_server_verified_at)
    if not driver.discord_server_member_verified and driver.discord_membership_issue in ("not_in_server", "unavailable", "revoked"):
        return DiscordMembershipVerification(driver.discord_membership_issue, verified_at)
    now = now if now is not None else datetime.now(timezone.utc)
    if verified_at is None or verified_at > now:
        return DiscordMembershipVerification("verification_required")
    if not driver.discord_server_member_verified:
        return DiscordMembershipVerification("verification_required", verified_at)

    expires_at = verified_at + timedelta(hours=min(168, max(1, ttl_hours)))
    status = "expired" if now >= expires_at else "verified"
    return DiscordMembershipVerification(status, verified_at, expires_at)


def can_preview_driver_directory(user: User | None) -> bool:
    """Directory moderation is a separate grant, never proof of membership."""
    return bool(
        user and user.is_active and (
            user.role == "owner"
            or (user.role in ("admin", "steward") and "drivers:moderate" in (user.permissions_json or []))
        )
    )


def evaluate_access_context(
    user: User | None,
    driver: DriverProfile | None,
    *,
    allow_staff_preview: bool = True,
    now: datetime | None = None,
) -> AccessContext:
    if user is None or not user.is_active:
        return AccessContext(state="guest", user=None, driver=None, is_staff=False)

    preview = allow_staff_preview and can_preview_driver_directory(user)

    # STATE C strictly requires Steam identity AND fresh, authorised ASRT Discord server
    # membership verification tied to a currently linked Discord User ID.
    # Discord OAuth linking alone (discord_linked_at) is NOT sufficient, and stale/missing
    # verification timestamps fail closed!
    settings = get_settings()
    if driver is not None and is_steam_identity_verified(driver):
        verification = get_discord_membership_verification(
            driver, settings.discord_membership_verification_ttl_hours, now=now
        )
        if verification.status == "verified":
            return AccessContext(
                state="verified_member",
                user=user,
                driver=driver,
                is_staff=preview,
                verification_stale=False,
            )
        return AccessContext(
            state="steam_only",
            user=user,
            driver=driver,
            is_staff=preview,
            verification_stale=driver.discord_server_member_verified,
        )

    return AccessContext(state="steam_only", user=user, driver=driver, is_staff=preview)


async def resolve_access_context(
    user: User | None,
    db: AsyncSession,
) -> AccessContext:
    if user is None:
        return evaluate_access_context(None, None)

    driver = await db.scalar(select(DriverProfile).where(DriverProfile.user_id == user.id))
    return evaluate_access_context(user, driver)


async def get_access_context(
    user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> AccessContext:
    return await resolve_access_context(user, db)


async def require_verified_member_access(
    ctx: AccessContext = Depends(get_access_context),
) -> AccessContext:
    """
    Enforces STATE C on all simulator directories, member driver search, and member-only endpoints.
    - Guest -> HTTP 401
    - Steam-authenticated without verified ASRT Discord server membership -> HTTP 403
    """
    if ctx.state == "guest":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={
                "code": "member_access_required",
                "access_state": "guest",
                "message": (
                    "Sign in with Steam and verify your ASRT Discord server membership "
                    "to use ASRT member features."
                ),
            },
        )
    if ctx.state != "verified_member":
        msg = (
            "Your ASRT Discord server membership verification has expired or is no longer valid. "
            "Please re-verify your ASRT Discord membership via the official server to restore access."
            if ctx.verification_stale
            else (
                "Steam sign-in is complete, but verified ASRT Discord server membership is "
                "required to use ASRT member features. Connect Discord and verify your membership "
                "through the official ASRT server."
            )
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "discord_membership_required",
                "access_state": "steam_only",
                "discord_linked": bool(ctx.driver and ctx.driver.discord_linked_at is not None),
                "discord_server_member_verified": False,
                "discord_verification_stale": ctx.verification_stale,
                "message": msg,
            },
        )
    return ctx


async def require_directory_access(ctx: AccessContext = Depends(get_access_context)) -> AccessContext:
    if ctx.is_staff:
        return ctx
    return await require_verified_member_access(ctx)


async def get_pit_shop_visibility(
    user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
) -> tuple[bool, bool]:
    """Returns (pit_shop_public_enabled, is_owner_or_admin)."""
    brand = (
        await db.execute(select(BrandSettings).where(BrandSettings.singleton_key == "primary"))
    ).scalar_one_or_none()
    enabled = bool(brand.pit_shop_public_enabled) if brand is not None else True
    is_admin = bool(user is not None and user.role in ("owner", "admin"))
    return enabled, is_admin


async def require_pit_shop_access(
    vis: tuple[bool, bool] = Depends(get_pit_shop_visibility),
) -> bool:
    """
    Enforces global ASRT.co PIT SHOP Published/Hidden visibility on all public marketplace APIs.
    Returns True if caller is viewing in Owner/Admin preview mode while globally Hidden, else False.
    Raises HTTP 403 for all non-admin callers when Hidden, exposing zero product/retailer data.
    """
    enabled, is_admin = vis
    if enabled:
        return False
    if is_admin:
        return True
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail={
            "code": "pit_shop_hidden",
            "pit_shop_public_enabled": False,
            "message": "ASRT.co Pit Shop is temporarily unavailable.",
        },
    )
