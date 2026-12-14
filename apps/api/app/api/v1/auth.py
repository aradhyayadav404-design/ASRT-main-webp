from datetime import datetime, timezone
import re
import secrets
from urllib.parse import urlencode
from uuid import UUID

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_policy import (
    get_discord_membership_verification,
    is_steam_identity_verified,
    resolve_access_context,
)
from app.core.config import get_settings
from app.core.database import get_db
from app.models.cms import BrandSettings
from app.core.security import (
    STEAM_STATE_COOKIE_NAME,
    clear_session_cookie,
    create_access_token,
    create_signed_state_token,
    get_current_user,
    get_optional_current_user,
    set_session_cookie,
    verify_password,
    verify_signed_state_token,
)
from app.models.drivers import DriverNotification, DriverProfile
from app.models.users import User
from app.schemas.auth import AuthCapabilitiesResponse, LoginRequest, TokenResponse
from app.services.steam import (
    SteamAuthError,
    build_steam_openid_redirect_url,
    fetch_steam_public_profile,
    steam_reconnect_hash,
    verify_steam_openid_callback,
)

router = APIRouter(prefix="/auth", tags=["Authentication"])


def _steam_callback_url(base_url: str, nonce: str, event: UUID | None) -> str:
    params = {"state": nonce}
    if event is not None:
        params["event"] = str(event)
    return f"{base_url}?{urlencode(params)}"


def _steam_state_purpose(event: UUID | None) -> str:
    return f"steam_openid:{event}" if event is not None else "steam_openid"


def _make_unique_slug(base_name: str, steam_id_64: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", "-", base_name.lower()).strip("-")[:48]
    suffix = steam_id_64[-6:]
    return f"{cleaned or 'driver'}-{suffix}"


async def _find_or_create_steam_driver(
    db: AsyncSession,
    *,
    steam_id_64: str,
    profile_url: str,
    display_name: str,
    avatar_url: str,
    country_code: str,
    import_source: str,
) -> tuple[User, DriverProfile, bool]:
    """
    Atomically finds an existing verified Steam driver (preventing duplicates)
    or creates a new User + DriverProfile on first login.
    Returns (user, driver_profile, is_new_account).
    """
    now = datetime.now(timezone.utc)
    existing_res = await db.execute(
        select(DriverProfile).where(or_(
            DriverProfile.steam_id_64 == steam_id_64,
            DriverProfile.steam_reconnect_hash == steam_reconnect_hash(steam_id_64),
        )).with_for_update()
    )
    driver = existing_res.scalar_one_or_none()

    if driver is not None:
        driver.steam_id_64 = steam_id_64
        driver.steam_reconnect_hash = None
        # Recognise existing account & refresh permitted Steam public fields without overwriting user edits
        driver.steam_verified_at = now
        driver.steam_profile_url = profile_url or driver.steam_profile_url
        if display_name:
            driver.steam_display_name = display_name
        if avatar_url:
            driver.steam_avatar_url = avatar_url
        if import_source:
            driver.steam_import_source = import_source
            driver.steam_profile_imported_at = now

        user: User | None = None
        if driver.user_id:
            user = (
                await db.execute(select(User).where(User.id == driver.user_id))
            ).scalar_one_or_none()
        if user is None:
            user = User(
                display_name=driver.racing_name,
                role="driver",
                is_active=True,
                last_login_at=now,
            )
            db.add(user)
            await db.flush()
            driver.user_id = user.id
        else:
            if not user.is_active:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="This ASRT account has been deactivated.",
                )
            user.last_login_at = now

        await db.commit()
        await db.refresh(user)
        await db.refresh(driver)
        return user, driver, False

    # First-time Steam login: create User + DriverProfile automatically
    initial_name = display_name or f"Driver {steam_id_64[-4:]}"
    user = User(
        display_name=initial_name,
        role="driver",
        is_active=True,
        last_login_at=now,
    )
    db.add(user)
    await db.flush()

    base_slug = _make_unique_slug(initial_name, steam_id_64)
    slug_exists = (
        await db.execute(select(DriverProfile.id).where(DriverProfile.slug == base_slug))
    ).scalar_one_or_none()
    slug = f"{base_slug}-{secrets.token_hex(2)}" if slug_exists else base_slug

    driver = DriverProfile(
        user_id=user.id,
        slug=slug,
        racing_name=initial_name,
        country_code=country_code,
        show_country_publicly=False,
        is_public=False,
        onboarding_status="in_progress",
        onboarding_step=1,
        approval_status="pending",
        steam_id_64=steam_id_64,
        steam_verified_at=now,
        steam_profile_url=profile_url,
        steam_display_name=display_name,
        steam_avatar_url=avatar_url,
        steam_profile_imported_at=now,
        steam_import_source=import_source,
        avatar_url=avatar_url,
    )
    db.add(driver)
    await db.flush()

    db.add(
        DriverNotification(
            driver_id=driver.id,
            category="onboarding",
            title="Welcome to ASRT — Complete Your Driver Profile",
            message=(
                "Your Steam account ownership has been verified. Complete your driver onboarding "
                "to check your Steam library, choose your privacy settings and apply for a grid listing."
            ),
            link_href="/drivers/onboarding",
        )
    )
    await db.commit()
    await db.refresh(user)
    await db.refresh(driver)
    return user, driver, True


@router.get("/capabilities", response_model=AuthCapabilitiesResponse)
async def get_auth_capabilities():
    """Transparently reports which external authentication credentials are configured."""
    settings = get_settings()
    notes: list[str] = [
        "Steam OpenID 2.0 verifies SteamID64 ownership server-side without ever requesting Steam passwords.",
        "Steam login does not automatically grant private profile access, verified game ownership, or sim racing skill ratings.",
        "Website and API operate independently of the future ARC Discord bot.",
    ]
    if not settings.discord_client_id:
        notes.append("Discord OAuth2 credentials (DISCORD_CLIENT_ID/SECRET) not yet configured in .env.")
    if not settings.steam_web_api_key:
        notes.append(
            "STEAM_WEB_API_KEY not set in .env; Steam OpenID login still verifies SteamID64 ownership, "
            "while public display name & avatar import activates once a free Steam Web API key is added."
        )

    local_dev_helpers = bool(
        not settings.is_production
        and settings.asrt_env.lower() in ("development", "test")
        and settings.enable_local_dev_auth_helpers
    )
    return AuthCapabilitiesResponse(
        owner_login_enabled=True,
        steam_openid_configured=bool(settings.steam_openid_return_url),
        steam_web_api_configured=bool(settings.steam_web_api_key),
        discord_oauth_configured=bool(settings.discord_client_id and settings.discord_client_secret),
        local_dev_auth_helpers_enabled=local_dev_helpers,
        ai_portrait_provider=settings.ai_portrait_provider,
        notes=notes,
    )


@router.post("/owner/login", response_model=TokenResponse)
async def owner_login(
    payload: LoginRequest,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    result = await db.execute(select(User).where(User.email == payload.email.lower()))
    user = result.scalar_one_or_none()
    if (
        user is None
        or user.role not in ("owner", "admin", "editor", "steward")
        or not user.password_hash
        or not verify_password(payload.password, user.password_hash)
        or not user.is_active
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )

    user.last_login_at = datetime.now(timezone.utc)
    await db.commit()

    token = create_access_token(subject=user.id, role=user.role, session_version=user.session_version)
    set_session_cookie(response, token)
    return TokenResponse(
        access_token=token,
        role=user.role,
        display_name=user.display_name,
    )


@router.get("/steam/login-url")
async def get_steam_openid_url():
    """Returns the official Steam OpenID 2.0 login start endpoint and verification scope."""
    settings = get_settings()
    return {
        "login_endpoint": f"{settings.backend_url}/api/v1/auth/steam/login",
        "authorization_url": build_steam_openid_redirect_url(
            return_to=settings.steam_openid_return_url,
            realm=settings.steam_openid_realm,
        ),
        "verification_scope": "SteamID64 account ownership via server-side check_authentication",
        "steam_web_api_import_enabled": bool(settings.steam_web_api_key),
    }


@router.get("/steam/login")
async def steam_openid_login(event: UUID | None = None):
    """Starts official Steam OpenID 2.0 browser redirect with signed CSRF state cookie."""
    settings = get_settings()
    nonce, signed_state = create_signed_state_token(_steam_state_purpose(event), ttl_seconds=600)
    return_to = _steam_callback_url(settings.steam_openid_return_url, nonce, event)
    redirect_url = build_steam_openid_redirect_url(
        return_to=return_to,
        realm=settings.steam_openid_realm,
    )
    response = RedirectResponse(url=redirect_url, status_code=status.HTTP_302_FOUND)
    response.set_cookie(
        key=STEAM_STATE_COOKIE_NAME,
        value=signed_state,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        max_age=600,
        path="/",
    )
    return response


@router.get("/steam/callback")
async def steam_openid_callback(
    request: Request,
    event: UUID | None = None,
    db: AsyncSession = Depends(get_db),
):
    """
    Validates Steam OpenID 2.0 response server-side, imports permitted public Steam metadata,
    creates or recognises the ASRT driver account, sets an HttpOnly session cookie, and redirects.
    """
    settings = get_settings()
    frontend_base = settings.frontend_url.rstrip("/")

    # 1. Verify CSRF state nonce cookie
    state_param = request.query_params.get("state")
    state_cookie = request.cookies.get(STEAM_STATE_COOKIE_NAME)

    def _error_redirect(auth_status: str, reason: str) -> RedirectResponse:
        params = {"auth_status": auth_status, "reason": reason}
        if event is not None:
            params.update({"tab": "events", "event": str(event)})
        resp = RedirectResponse(
            url=(
                f"{frontend_base}/drivers/portal?{urlencode(params)}"
                if event is not None
                else f"{frontend_base}/drivers?{urlencode(params)}#steam-login"
            ),
            status_code=status.HTTP_302_FOUND,
        )
        resp.delete_cookie(STEAM_STATE_COOKIE_NAME, path="/")
        return resp

    if not state_param or not verify_signed_state_token(state_cookie, state_param, _steam_state_purpose(event)):
        return _error_redirect("error", "invalid_state")

    # 2. Verify cryptographic Steam OpenID 2.0 signature server-to-server
    if request.query_params.get("openid.mode") == "id_res":
        expected_return_to = _steam_callback_url(settings.steam_openid_return_url, state_param, event)
        signed_fields = set(request.query_params.get("openid.signed", "").split(","))
        if (
            request.query_params.get("openid.return_to") != expected_return_to
            or not {"return_to", "claimed_id"}.issubset(signed_fields)
        ):
            return _error_redirect("error", "invalid_return_to")
    try:
        steam_id_64 = await verify_steam_openid_callback(request.query_params)
    except SteamAuthError as exc:
        if exc.code == "cancelled":
            return _error_redirect("cancelled", "user_cancelled")
        return _error_redirect("error", exc.code)

    # 3. Import permitted public Steam profile fields via official Steam Web API (if key set)
    steam_profile = await fetch_steam_public_profile(
        steam_id_64,
        steam_web_api_key=settings.steam_web_api_key,
    )

    # 4. Find existing account (no duplicates) or create first-time ASRT Driver account
    try:
        user, driver, is_new = await _find_or_create_steam_driver(
            db,
            steam_id_64=steam_profile.steam_id_64,
            profile_url=steam_profile.profile_url,
            display_name=steam_profile.display_name,
            avatar_url=steam_profile.avatar_url,
            country_code=steam_profile.country_code,
            import_source=steam_profile.import_source,
        )
    except HTTPException:
        return _error_redirect("error", "account_deactivated")
    except IntegrityError:
        await db.rollback()
        return _error_redirect("error", "account_conflict")

    # 5. Issue HttpOnly session cookie & route to Onboarding (new/incomplete) or Driver Portal
    token = create_access_token(subject=user.id, role=user.role, session_version=user.session_version)
    needs_onboarding = is_new or driver.onboarding_status != "completed"
    target_path = "/drivers/onboarding" if needs_onboarding else "/drivers/portal"
    params = {"welcome": "1"} if needs_onboarding else {}
    if event is not None:
        if not needs_onboarding:
            params["tab"] = "events"
        params["event"] = str(event)
    if params:
        target_path += f"?{urlencode(params)}"
    response = RedirectResponse(
        url=f"{frontend_base}{target_path}",
        status_code=status.HTTP_302_FOUND,
    )
    response.delete_cookie(STEAM_STATE_COOKIE_NAME, path="/")
    set_session_cookie(response, token, settings)
    return response


@router.get("/me")
async def get_current_session(
    user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    ctx = await resolve_access_context(user, db)
    brand = (
        await db.execute(select(BrandSettings).where(BrandSettings.singleton_key == "primary"))
    ).scalar_one_or_none()
    discord_invite_url = brand.discord_invite_url if brand else ""
    pit_shop_public_enabled = bool(brand.pit_shop_public_enabled) if brand else True

    if user is None:
        return {
            "authenticated": False,
            "access_state": "guest",
            "discord_invite_url": discord_invite_url,
            "pit_shop_public_enabled": pit_shop_public_enabled,
            "user": None,
            "driver": None,
        }

    driver = ctx.driver
    discord_membership = (
        get_discord_membership_verification(driver, get_settings().discord_membership_verification_ttl_hours)
        if driver is not None else None
    )

    return {
        "authenticated": True,
        "access_state": ctx.state,
        "can_preview_directory": ctx.is_staff,
        "membership_expires_at": discord_membership.expires_at if discord_membership else None,
        "discord_verification_stale": ctx.verification_stale,
        "discord_invite_url": discord_invite_url,
        "pit_shop_public_enabled": pit_shop_public_enabled,
        "user": {
            "id": user.id,
            "display_name": user.display_name,
            "role": user.role,
            "permissions": user.permissions_json or [],
            "last_login_at": user.last_login_at.isoformat() if user.last_login_at else None,
        },
        "driver": (
            {
                "id": driver.id,
                "slug": driver.slug,
                "racing_name": driver.racing_name,
                "onboarding_status": driver.onboarding_status,
                "onboarding_step": driver.onboarding_step,
                "approval_status": driver.approval_status,
                "steam_verified": is_steam_identity_verified(driver),
                "steam_import_source": driver.steam_import_source,
                "discord_linked": bool(discord_membership and discord_membership.status != "not_connected"),
                "discord_username": driver.discord_username,
                "discord_server_member_verified": bool(
                    discord_membership and discord_membership.status == "verified"
                ),
                "is_public": driver.is_public,
                "is_sim_shepherd": driver.is_sim_shepherd,
            }
            if driver
            else None
        ),
    }


@router.post("/logout")
async def logout(
    response: Response,
    user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    if user:
        # HTTP and WebSocket clients check this generation against the database.
        await db.execute(
            update(User).where(User.id == user.id, User.session_version == user.session_version)
            .values(session_version=User.session_version + 1)
        )
        await db.commit()
    clear_session_cookie(response)
    return {"status": "logged_out", "message": "Signed out of ASRT on all devices."}


DISCORD_STATE_COOKIE_NAME = "asrt_discord_state"


@router.get("/discord/login")
async def discord_oauth_link_start(
    user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Starts official Discord OAuth2 account linking (identify scope ONLY) for a Steam-authenticated driver.
    Never used as standalone website login; Steam remains the only website authentication method.
    """
    settings = get_settings()
    if not settings.discord_client_id or not settings.discord_client_secret:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Discord OAuth2 credentials (DISCORD_CLIENT_ID / DISCORD_CLIENT_SECRET) "
                "are not configured in .env yet."
            ),
        )
    driver = await db.scalar(select(DriverProfile).where(DriverProfile.user_id == user.id))
    if driver is None or not is_steam_identity_verified(driver):
        raise HTTPException(status_code=403, detail="Sign in with Steam before connecting Discord.")
    nonce, signed_state = create_signed_state_token(f"discord_link:{user.id}", ttl_seconds=600)
    auth_url = "https://discord.com/api/oauth2/authorize?" + urlencode(
        {
            "client_id": settings.discord_client_id,
            "redirect_uri": settings.discord_redirect_uri,
            "response_type": "code",
            "scope": "identify",
            "state": nonce,
        }
    )
    resp = RedirectResponse(url=auth_url, status_code=status.HTTP_302_FOUND)
    resp.set_cookie(
        key=DISCORD_STATE_COOKIE_NAME,
        value=signed_state,
        httponly=True,
        secure=settings.is_production,
        samesite="lax",
        max_age=600,
        path="/",
    )
    return resp


@router.get("/discord/callback")
async def discord_oauth_link_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    Completes official Discord OAuth2 identity linking for the signed-in ASRT driver.
    NOTE: Linking Discord verifies Discord User ID + username ONLY — it NEVER sets
    discord_server_member_verified=True (which requires authorised ARC bot server verification).
    """
    settings = get_settings()
    frontend_base = settings.frontend_url.rstrip("/")

    def _portal_redirect(msg: str) -> RedirectResponse:
        r = RedirectResponse(
            url=f"{frontend_base}/drivers/portal?tab=accounts&discord_status={msg}",
            status_code=status.HTTP_302_FOUND,
        )
        r.delete_cookie(DISCORD_STATE_COOKIE_NAME, path="/")
        return r

    if user is None or not code:
        return _portal_redirect("cancelled")
    state_cookie = request.cookies.get(DISCORD_STATE_COOKIE_NAME)
    if not verify_signed_state_token(state_cookie, state, f"discord_link:{user.id}"):
        return _portal_redirect("invalid_state")
    if not settings.discord_client_id or not settings.discord_client_secret:
        return _portal_redirect("not_configured")

    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            tok_res = await client.post(
                "https://discord.com/api/oauth2/token",
                data={
                    "client_id": settings.discord_client_id,
                    "client_secret": settings.discord_client_secret,
                    "grant_type": "authorization_code",
                    "code": code,
                    "redirect_uri": settings.discord_redirect_uri,
                },
                headers={"Content-Type": "application/x-www-form-urlencoded"},
            )
            if tok_res.status_code != 200:
                return _portal_redirect("token_failed")
            access_tok = tok_res.json().get("access_token")
            if not isinstance(access_tok, str) or not access_tok:
                return _portal_redirect("token_failed")
            me_res = await client.get(
                "https://discord.com/api/v10/users/@me",
                headers={"Authorization": f"Bearer {access_tok}"},
            )
            if me_res.status_code != 200:
                return _portal_redirect("profile_failed")
            duser = me_res.json()
    except (httpx.HTTPError, ValueError, AttributeError):
        return _portal_redirect("network_error")

    if not isinstance(duser, dict):
        return _portal_redirect("invalid_profile")
    discord_uid = str(duser.get("id", "")).strip()
    discord_uname = str(duser.get("username", "")).strip()
    avatar_hash = duser.get("avatar")
    avatar_url = (
        f"https://cdn.discordapp.com/avatars/{discord_uid}/{avatar_hash}.png"
        if (discord_uid and avatar_hash)
        else ""
    )
    if not re.fullmatch(r"[0-9]{17,20}", discord_uid) or not discord_uname or len(discord_uname) > 120:
        return _portal_redirect("invalid_profile")

    # Prevent account-linking abuse (same Discord ID on two drivers)
    conflict = (
        await db.execute(
            select(DriverProfile).where(
                DriverProfile.discord_user_id == discord_uid,
                or_(DriverProfile.user_id != user.id, DriverProfile.user_id.is_(None)),
            )
        )
    ).scalar_one_or_none()
    if conflict is not None:
        return _portal_redirect("already_linked_elsewhere")

    driver = await db.scalar(select(DriverProfile).where(DriverProfile.user_id == user.id).with_for_update())
    if driver is None:
        return _portal_redirect("no_driver_profile")
    if not is_steam_identity_verified(driver):
        return _portal_redirect("steam_required")
    if driver.discord_user_id and driver.discord_user_id != discord_uid:
        return _portal_redirect("unlink_first")

    driver.discord_user_id = discord_uid
    driver.discord_username = discord_uname
    driver.discord_avatar_url = avatar_url
    driver.discord_linked_at = datetime.now(timezone.utc)
    # Linking Discord alone is NEVER proof of ASRT Discord server membership!
    driver.discord_server_member_verified = False
    driver.discord_membership_issue = ""
    driver.discord_server_verified_at = None
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        return _portal_redirect("already_linked_elsewhere")
    return _portal_redirect("linked")


class SimulatedLocalTestRequest(BaseModel):
    racing_name: str = Field(default="Local QA Driver", min_length=2, max_length=80)
    steam_id_suffix: str = Field(default="990001", pattern=r"^\d{6}$")


LOCAL_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost", "testclient"}


def _enforce_local_dev_helper_guard(request: Request) -> None:
    """
    Strictly restricts local dev helper auth endpoints to:
    1. Non-production development/test environment
    2. Explicit opt-in via ENABLE_LOCAL_DEV_AUTH_HELPERS=true
    3. Direct loopback client only (never proxied remote clients)
    """
    settings = get_settings()
    if (
        settings.is_production
        or settings.asrt_env.lower() not in ("development", "test")
        or not settings.enable_local_dev_auth_helpers
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Not found.")

    forwarded = (request.headers.get("x-forwarded-for") or "").strip()
    if forwarded:
        first_hop = forwarded.split(",")[0].strip()
        if first_hop not in LOCAL_LOOPBACK_HOSTS:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Local development auth helpers are restricted to direct loopback access.",
            )

    client_host = request.client.host if request.client else ""
    if client_host not in LOCAL_LOOPBACK_HOSTS:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Local development auth helpers are restricted to direct loopback access.",
        )


@router.post("/dev/simulated-driver-session")
async def create_simulated_local_test_session(
    payload: SimulatedLocalTestRequest,
    request: Request,
    response: Response,
    db: AsyncSession = Depends(get_db),
):
    """
    LOCAL DEVELOPMENT / AUTOMATED QA ONLY (disabled by default; HTTP 404 unless explicitly enabled).
    Creates a clearly labelled SIMULATED test session for local onboarding & Driver Portal testing
    without ever representing it as real Steam OpenID authentication.
    """
    _enforce_local_dev_helper_guard(request)
    settings = get_settings()

    simulated_steam_id = f"76561199999{payload.steam_id_suffix}"
    user, driver, is_new = await _find_or_create_steam_driver(
        db,
        steam_id_64=simulated_steam_id,
        profile_url=f"https://steamcommunity.com/profiles/{simulated_steam_id}",
        display_name=payload.racing_name,
        avatar_url="",
        country_code="",
        import_source="simulated_local_test",
    )
    token = create_access_token(subject=user.id, role=user.role, session_version=user.session_version)
    set_session_cookie(response, token, settings)
    return {
        "authenticated": True,
        "simulated_local_test": True,
        "warning": "SIMULATED LOCAL TEST ACCOUNT — NOT REAL STEAM OPENID AUTHENTICATION.",
        "is_new_account": is_new,
        "driver_id": driver.id,
        "slug": driver.slug,
        "onboarding_status": driver.onboarding_status,
        "access_token": token,
    }


@router.post("/dev/simulated-owner-session")
async def create_simulated_local_owner_session(
    request: Request,
    response: Response,
    current_user: User | None = Depends(get_optional_current_user),
    db: AsyncSession = Depends(get_db),
):
    """
    LOCAL DEVELOPMENT / AUTOMATED QA ONLY (disabled by default; HTTP 404 in production
    or when ENABLE_LOCAL_DEV_AUTH_HELPERS is not explicitly true; restricted to direct
    loopback access; ordinary authenticated non-owner users are blocked with HTTP 403).
    """
    _enforce_local_dev_helper_guard(request)
    if current_user is not None and current_user.role != "owner":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Ordinary authenticated accounts cannot start a local development owner session.",
        )
    settings = get_settings()

    dev_email = "local-owner@asrt.local"
    owner = (
        await db.execute(select(User).where(User.email == dev_email))
    ).scalar_one_or_none()
    now = datetime.now(timezone.utc)
    if owner is None:
        owner = User(
            email=dev_email,
            display_name="ASRT Local Owner",
            role="owner",
            is_active=True,
            last_login_at=now,
        )
        db.add(owner)
    else:
        owner.role = "owner"
        owner.is_active = True
        owner.last_login_at = now
    await db.commit()
    await db.refresh(owner)

    token = create_access_token(subject=owner.id, role=owner.role, session_version=owner.session_version)
    set_session_cookie(response, token, settings)
    return {
        "authenticated": True,
        "simulated_local_owner": True,
        "warning": "LOCAL DEVELOPMENT OWNER SESSION — DISABLED IN PRODUCTION.",
        "user_id": owner.id,
        "role": owner.role,
        "display_name": owner.display_name,
        "access_token": token,
    }
