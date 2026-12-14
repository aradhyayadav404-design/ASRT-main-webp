"""
Official ASRT Discord Bot & Guild Verification Service (Discord API v10).

Strict security & reliability guarantees:
- Uses ONLY official Discord Bot REST API (Authorization: Bot <DISCORD_BOT_TOKEN>) — zero scraping, zero self-bots.
- Never grants owner, administrator, moderator, or steward roles automatically (hard-blocked by key AND Discord permission bits).
- Respects Discord role hierarchy (bot_top_role_position > target role position).
- Prevents duplicate role assignments (skips roles already held by the guild member).
- Fails closed whenever membership cannot be verified, user left the server (404), or Discord API is unavailable.
- Never treats clicking an invite URL or completing Discord OAuth as proof of guild membership.
"""

from datetime import datetime, timezone
import re
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models.drivers import DriverProfile
from app.models.integrations import DiscordIntegrationState, DiscordRoleMapping

DISCORD_API_BASE = "https://discord.com/api/v10"
INVITE_CODE_RE = re.compile(
    r"^https://(?:discord\.gg|discord\.com/invite|discordapp\.com/invite)/([A-Za-z0-9-]+)$",
    re.IGNORECASE,
)
SNOWFLAKE_RE = re.compile(r"^\d{17,20}$")

# Hard-blocked privileged role keys that may NEVER be assigned automatically
PRIVILEGED_ROLE_KEYS = frozenset({"owner", "admin", "administrator", "moderator", "steward", "staff"})

# Discord permission bits that indicate privileged/staff authority (NEVER auto-assignable!)
# KICK_MEMBERS (0x2) | BAN_MEMBERS (0x4) | ADMINISTRATOR (0x8) | MANAGE_CHANNELS (0x10)
# MANAGE_GUILD (0x20) | MANAGE_ROLES (0x10000000) | MODERATE_MEMBERS (0x10000000000)
DANGEROUS_DISCORD_PERMISSION_BITS = 0x2 | 0x4 | 0x8 | 0x10 | 0x20 | 0x10000000 | 0x10000000000


def extract_discord_invite_code(invite_url: str) -> str | None:
    match = INVITE_CODE_RE.match((invite_url or "").strip())
    return match.group(1) if match else None


def is_privileged_role_key(role_key: str) -> bool:
    return (role_key or "").strip().lower() in PRIVILEGED_ROLE_KEYS


def has_dangerous_discord_permissions(permissions_str: str | int | None) -> bool:
    if permissions_str in (None, ""):
        return True
    try:
        bits = int(permissions_str or 0)
    except (ValueError, TypeError):
        return True  # fail closed on unparseable permissions
    return bool(bits & DANGEROUS_DISCORD_PERMISSION_BITS)


async def get_or_create_integration_state(db: AsyncSession) -> DiscordIntegrationState:
    state = (
        await db.execute(
            select(DiscordIntegrationState).where(
                DiscordIntegrationState.singleton_key == "primary"
            )
        )
    ).scalar_one_or_none()
    if state is None:
        settings = get_settings()
        state = DiscordIntegrationState(
            singleton_key="primary",
            guild_id=settings.discord_guild_id.strip(),
            status="unconfigured" if not (settings.discord_bot_token and settings.discord_guild_id) else "degraded",
        )
        db.add(state)
        await db.flush()
    return state


async def check_discord_invite_status(
    invite_url: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """
    Validates invite URL format and checks official Discord Invite API metadata.
    Never claims an invite is permanent or unlimited unless Discord explicitly returns expires_at=None.
    """
    trimmed = (invite_url or "").strip()
    code = extract_discord_invite_code(trimmed)
    if not code:
        return {
            "url": trimmed,
            "format_valid": False,
            "reachable": False,
            "valid": False,
            "guild_name": None,
            "guild_id": None,
            "expires_at": None,
            "expiry_status": "invalid_format",
            "message": "Invite URL must use https://discord.gg/<code> or https://discord.com/invite/<code>.",
        }

    own_client = client is None
    http = client or httpx.AsyncClient(timeout=8.0)
    try:
        res = await http.get(f"{DISCORD_API_BASE}/invites/{code}?with_counts=true")
        if res.status_code == 200:
            data = res.json()
            guild = data.get("guild") or {}
            expires_at = data.get("expires_at")
            expiry_status = (
                "no_expiration_reported" if expires_at is None else f"expires_at:{expires_at}"
            )
            return {
                "url": trimmed,
                "code": code,
                "format_valid": True,
                "reachable": True,
                "valid": True,
                "guild_name": guild.get("name"),
                "guild_id": guild.get("id"),
                "approximate_member_count": data.get("approximate_member_count"),
                "expires_at": expires_at,
                "expiry_status": expiry_status,
                "message": (
                    f"Valid Discord invite for '{guild.get('name', 'Unknown Server')}'. "
                    + (
                        "Discord did not report an expiration timestamp (verify max_uses inside Server Settings -> Invites)."
                        if expires_at is None
                        else f"Invite expires at {expires_at}."
                    )
                ),
            }
        if res.status_code == 404:
            return {
                "url": trimmed,
                "code": code,
                "format_valid": True,
                "reachable": True,
                "valid": False,
                "guild_name": None,
                "guild_id": None,
                "expires_at": None,
                "expiry_status": "expired_or_revoked",
                "message": "Discord reported this invite code does not exist, has expired, or was revoked.",
            }
        return {
            "url": trimmed,
            "code": code,
            "format_valid": True,
            "reachable": False,
            "valid": False,
            "guild_name": None,
            "guild_id": None,
            "expires_at": None,
            "expiry_status": f"http_{res.status_code}",
            "message": f"Discord Invite API returned HTTP {res.status_code}; cannot confirm invite permanence.",
        }
    except httpx.HTTPError as exc:
        return {
            "url": trimmed,
            "code": code,
            "format_valid": True,
            "reachable": False,
            "valid": False,
            "guild_name": None,
            "guild_id": None,
            "expires_at": None,
            "expiry_status": "network_unavailable",
            "message": f"Could not reach Discord API ({type(exc).__name__}); invite settings unverified.",
        }
    finally:
        if own_client:
            await http.aclose()


async def verify_guild_and_bot_health(
    db: AsyncSession,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """
    Verifies official Discord bot credentials, configured Guild ID, bot user identity,
    and highest bot role position for role-hierarchy enforcement.
    """
    settings = get_settings()
    state = await get_or_create_integration_state(db)
    token = settings.discord_bot_token.strip()
    guild_id = settings.discord_guild_id.strip()
    now = datetime.now(timezone.utc)

    if not token or not guild_id:
        state.guild_id = guild_id
        state.status = "unconfigured"
        state.last_error = (
            "DISCORD_BOT_TOKEN and DISCORD_GUILD_ID must both be configured in server environment variables."
        )
        await db.commit()
        return {
            "configured": False,
            "status": "unconfigured",
            "guild_id": guild_id,
            "message": state.last_error,
        }

    headers = {"Authorization": f"Bot {token}"}
    own_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        me_res = await http.get(f"{DISCORD_API_BASE}/users/@me", headers=headers)
        if me_res.status_code != 200:
            raise RuntimeError(f"Discord bot token authentication failed (HTTP {me_res.status_code}).")
        me_data = me_res.json()
        bot_uid = str(me_data.get("id", ""))
        bot_uname = str(me_data.get("username", ""))

        guild_res = await http.get(f"{DISCORD_API_BASE}/guilds/{guild_id}", headers=headers)
        if guild_res.status_code != 200:
            raise RuntimeError(
                f"Configured Guild ID {guild_id} not accessible by bot (HTTP {guild_res.status_code})."
            )
        guild_data = guild_res.json()
        roles_list = guild_data.get("roles") or []
        role_pos_map = {str(r.get("id")): int(r.get("position", 0)) for r in roles_list}

        bot_top_pos = 0
        bot_mem_res = await http.get(
            f"{DISCORD_API_BASE}/guilds/{guild_id}/members/{bot_uid}", headers=headers
        )
        if bot_mem_res.status_code == 200:
            bot_roles = bot_mem_res.json().get("roles") or []
            bot_top_pos = max((role_pos_map.get(str(rid), 0) for rid in bot_roles), default=0)

        state.guild_id = guild_id
        state.guild_name = str(guild_data.get("name", ""))
        state.bot_user_id = bot_uid
        state.bot_username = bot_uname
        state.bot_top_role_position = bot_top_pos
        state.status = "healthy"
        state.last_verified_at = now
        state.last_error = ""
        state.consecutive_failures = 0
        await db.commit()

        return {
            "configured": True,
            "status": "healthy",
            "guild_id": guild_id,
            "guild_name": state.guild_name,
            "bot_user_id": bot_uid,
            "bot_username": bot_uname,
            "bot_top_role_position": bot_top_pos,
            "guild_roles_count": len(roles_list),
            "verified_at": now.isoformat(),
        }
    except (httpx.HTTPError, RuntimeError) as exc:
        state.guild_id = guild_id
        state.status = "error"
        state.last_error = str(exc)
        state.consecutive_failures = (state.consecutive_failures or 0) + 1
        await db.commit()
        return {
            "configured": True,
            "status": "error",
            "guild_id": guild_id,
            "message": str(exc),
        }
    finally:
        if own_client:
            await http.aclose()


async def _discord_snapshot_current(db: AsyncSession, driver: DriverProfile, *, lock: bool = True) -> bool:
    """An in-flight bot request must never restore an unlinked or revoked identity."""
    current = select(DriverProfile.id).where(
        DriverProfile.id == driver.id,
        DriverProfile.discord_user_id == driver.discord_user_id,
        DriverProfile.updated_at == driver.updated_at,
    )
    return bool(await db.scalar(current.with_for_update() if lock else current))


async def verify_driver_membership_and_sync_roles(
    db: AsyncSession,
    driver: DriverProfile,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """
    Verifies a driver's actual membership in the configured ASRT Discord guild via official Bot API,
    updates website membership state (failing closed on non-membership or API outage), and assigns
    ONLY approved automatic non-privileged roles while respecting hierarchy and avoiding duplicates.
    """
    settings = get_settings()
    state = await get_or_create_integration_state(db)
    token = settings.discord_bot_token.strip()
    guild_id = settings.discord_guild_id.strip()
    now = datetime.now(timezone.utc)

    if not driver.discord_user_id or not SNOWFLAKE_RE.match(driver.discord_user_id.strip()):
        driver.discord_server_member_verified = False
        driver.discord_server_verified_at = None
        await db.commit()
        return {
            "status": "no_discord_linked",
            "is_server_member": False,
            "roles_assigned": [],
            "roles_skipped": [],
            "message": "Link a verified Discord account via OAuth before server membership can be checked.",
        }

    if not token or not SNOWFLAKE_RE.fullmatch(guild_id):
        return {
            "status": "bot_unconfigured",
            "is_server_member": False,
            "roles_assigned": [],
            "roles_skipped": [],
            "message": (
                "Official ASRT Discord bot credentials (DISCORD_BOT_TOKEN / DISCORD_GUILD_ID) "
                "are not configured yet. Membership cannot be verified automatically until configured."
            ),
        }

    headers = {"Authorization": f"Bot {token}"}
    discord_uid = driver.discord_user_id.strip()
    changed = {
        "status": "account_changed", "is_server_member": False,
        "roles_assigned": [], "roles_skipped": [],
        "message": "Your account changed during verification. Refresh the portal and try again.",
    }
    own_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    try:
        mem_res = await http.get(
            f"{DISCORD_API_BASE}/guilds/{guild_id}/members/{discord_uid}", headers=headers
        )
        if mem_res.status_code == 404:
            # User is NOT in the ASRT Discord server -> fail closed & revoke immediately!
            if not await _discord_snapshot_current(db, driver):
                return changed
            driver.discord_server_member_verified = False
            driver.discord_membership_issue = "not_in_server"
            driver.discord_server_verified_at = None
            state.last_sync_at = now
            state.status = "healthy"
            state.last_error = ""
            state.consecutive_failures = 0
            await db.commit()
            return {
                "status": "not_in_server",
                "is_server_member": False,
                "roles_assigned": [],
                "roles_skipped": [],
                "message": "Discord account is not currently a member of the official ASRT Discord server.",
            }
        if mem_res.status_code != 200:
            raise RuntimeError(
                f"Discord member verification returned HTTP {mem_res.status_code}."
            )

        member_data = mem_res.json()
        if str((member_data.get("user") or {}).get("id", "")) != discord_uid:
            raise RuntimeError("Discord did not return the linked member.")
        current_role_ids = {str(r) for r in (member_data.get("roles") or [])}

        if not await _discord_snapshot_current(db, driver, lock=False):
            return changed

        # Fetch guild roles to enforce role hierarchy & dangerous permission bit block
        roles_by_id: dict[str, dict[str, Any]] = {}
        roles_res = await http.get(f"{DISCORD_API_BASE}/guilds/{guild_id}/roles", headers=headers)
        if roles_res.status_code == 200:
            for r in roles_res.json():
                roles_by_id[str(r.get("id"))] = r

        mappings = (
            await db.execute(
                select(DiscordRoleMapping)
                .where(
                    DiscordRoleMapping.is_active.is_(True),
                    DiscordRoleMapping.assignment_mode == "automatic",
                    DiscordRoleMapping.auto_assign_on_verify.is_(True),
                )
                .order_by(DiscordRoleMapping.sort_order.asc())
            )
        ).scalars().all()

        assigned: list[str] = []
        skipped: list[dict[str, str]] = []
        bot_top_pos = state.bot_top_role_position or 0

        for m in mappings:
            rid = (m.discord_role_id or "").strip()
            if not rid or not SNOWFLAKE_RE.match(rid):
                skipped.append({"role_key": m.role_key, "reason": "discord_role_id_unconfigured"})
                continue
            if is_privileged_role_key(m.role_key):
                skipped.append({"role_key": m.role_key, "reason": "privileged_role_blocked"})
                continue
            if rid in current_role_ids:
                skipped.append({"role_key": m.role_key, "reason": "already_assigned"})
                continue
            guild_role = roles_by_id.get(rid)
            if guild_role is None or guild_role.get("managed") or not bot_top_pos or state.guild_id != guild_id:
                skipped.append({"role_key": m.role_key, "reason": "role_or_hierarchy_unverified"})
                continue
            if guild_role is not None:
                if has_dangerous_discord_permissions(guild_role.get("permissions")):
                    skipped.append(
                        {"role_key": m.role_key, "reason": "dangerous_discord_permissions_blocked"}
                    )
                    continue
                role_pos = int(guild_role.get("position", 0))
                if bot_top_pos > 0 and role_pos >= bot_top_pos:
                    skipped.append({"role_key": m.role_key, "reason": "role_above_bot_hierarchy"})
                    continue

            put_res = await http.put(
                f"{DISCORD_API_BASE}/guilds/{guild_id}/members/{discord_uid}/roles/{rid}",
                headers={**headers, "X-Audit-Log-Reason": "ASRT verified member automatic role"},
            )
            if put_res.status_code in (200, 204):
                assigned.append(m.role_key)
                current_role_ids.add(rid)
            else:
                skipped.append(
                    {"role_key": m.role_key, "reason": f"discord_api_http_{put_res.status_code}"}
                )

        if not await _discord_snapshot_current(db, driver):
            return changed
        driver.discord_server_member_verified = True
        driver.discord_membership_issue = ""
        driver.discord_server_verified_at = now
        state.last_sync_at = now
        state.last_verified_at = now
        state.status = "healthy"
        state.last_error = ""
        state.consecutive_failures = 0
        await db.commit()
        return {
            "status": "verified",
            "is_server_member": True,
            "verified_at": now.isoformat(),
            "roles_assigned": assigned,
            "roles_skipped": skipped,
            "message": "ASRT Discord server membership verified via official Discord Bot API.",
        }
    except (httpx.HTTPError, RuntimeError, ValueError, TypeError, AttributeError) as exc:
        # Fail closed on outage: NEVER mark unverified user as verified when Discord API fails!
        if not await _discord_snapshot_current(db, driver):
            return changed
        driver.discord_server_member_verified = False
        driver.discord_membership_issue = "unavailable"
        state.status = "degraded"
        state.last_error = str(exc)
        state.consecutive_failures = (state.consecutive_failures or 0) + 1
        await db.commit()
        return {
            "status": "provider_error",
            "is_server_member": False,
            "roles_assigned": [],
            "roles_skipped": [],
            "message": "Discord verification is temporarily unavailable. Please try again later.",
        }
    finally:
        if own_client:
            await http.aclose()


# ---------------------------------------------------------------------------
# Cached Live Discord Community Counts (Total Server Members vs Online Now)
# ---------------------------------------------------------------------------
_COMMUNITY_STATS_CACHE: dict[str, Any] = {"expires_at": 0.0, "payload": None}
_COMMUNITY_STATS_TTL_SECONDS = 300.0


def clear_discord_community_stats_cache() -> None:
    _COMMUNITY_STATS_CACHE["expires_at"] = 0.0
    _COMMUNITY_STATS_CACHE["payload"] = None


async def fetch_discord_community_stats(
    db: AsyncSession,
    *,
    force_refresh: bool = False,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """
    Retrieves genuine ASRT Discord server counts (distinct total members vs online presence):
    1. Prefers official Discord Bot Guild API (/guilds/{guild_id}?with_counts=true) when bot credentials are set.
    2. Falls back cleanly to official Discord Invite API (/invites/{code}?with_counts=true) for the
       owner-configured canonical ASRT Discord invite URL (still official Discord API, zero bot token leak).
    3. Fails honestly as unavailable if Discord cannot be reached — NEVER returns invented counts.
    """
    import time
    from app.models.cms import BrandSettings

    now_mono = time.monotonic()
    if (
        not force_refresh
        and client is None
        and _COMMUNITY_STATS_CACHE["payload"] is not None
        and now_mono < float(_COMMUNITY_STATS_CACHE["expires_at"])
    ):
        return dict(_COMMUNITY_STATS_CACHE["payload"])

    settings = get_settings()
    bot_token = (settings.discord_bot_token or "").strip()
    guild_id = (settings.discord_guild_id or "").strip()
    now_iso = datetime.now(timezone.utc).isoformat()

    brand = (
        await db.execute(select(BrandSettings).where(BrandSettings.singleton_key == "primary"))
    ).scalar_one_or_none()
    invite_url = (brand.discord_invite_url or "").strip() if brand else ""
    invite_code = extract_discord_invite_code(invite_url)

    own_client = client is None
    http = client or httpx.AsyncClient(timeout=8.0)

    def _unavailable(reason: str) -> dict[str, Any]:
        return {
            "available": False,
            "guild_name": None,
            "total_members": None,
            "online_members": None,
            "source": "unavailable",
            "last_updated_at": now_iso,
            "cache_ttl_seconds": int(_COMMUNITY_STATS_TTL_SECONDS),
            "note": reason,
        }

    try:
        # Path A: Authorised Discord Bot Guild API v10
        if bot_token and guild_id and SNOWFLAKE_RE.match(guild_id):
            res = await http.get(
                f"{DISCORD_API_BASE}/guilds/{guild_id}?with_counts=true",
                headers={"Authorization": f"Bot {bot_token}"},
            )
            if res.status_code == 200:
                data = res.json()
                total = data.get("approximate_member_count")
                online = data.get("approximate_presence_count")
                payload = {
                    "available": total is not None,
                    "guild_name": data.get("name"),
                    "total_members": int(total) if isinstance(total, int) else None,
                    "online_members": int(online) if isinstance(online, int) else None,
                    "source": "discord_bot_guild_api",
                    "last_updated_at": now_iso,
                    "cache_ttl_seconds": int(_COMMUNITY_STATS_TTL_SECONDS),
                    "note": (
                        "Approximate total server members and currently online presence retrieved "
                        "via official Discord Bot Guild API (cached 5 minutes)."
                    ),
                }
                if client is None:
                    _COMMUNITY_STATS_CACHE["payload"] = payload
                    _COMMUNITY_STATS_CACHE["expires_at"] = now_mono + _COMMUNITY_STATS_TTL_SECONDS
                return payload

        # Path B: Official Discord Public Invite API v10 for canonical ASRT server invite
        if invite_code:
            res = await http.get(f"{DISCORD_API_BASE}/invites/{invite_code}?with_counts=true")
            if res.status_code == 200:
                data = res.json()
                guild = data.get("guild") or {}
                total = data.get("approximate_member_count")
                online = data.get("approximate_presence_count")
                payload = {
                    "available": total is not None,
                    "guild_name": guild.get("name"),
                    "total_members": int(total) if isinstance(total, int) else None,
                    "online_members": int(online) if isinstance(online, int) else None,
                    "source": "discord_invite_api",
                    "last_updated_at": now_iso,
                    "cache_ttl_seconds": int(_COMMUNITY_STATS_TTL_SECONDS),
                    "note": (
                        "Approximate total Discord server members and currently online members "
                        "retrieved via official Discord API (cached 5 minutes)."
                    ),
                }
                if client is None:
                    _COMMUNITY_STATS_CACHE["payload"] = payload
                    _COMMUNITY_STATS_CACHE["expires_at"] = now_mono + _COMMUNITY_STATS_TTL_SECONDS
                return payload
            if res.status_code == 429:
                return _unavailable("Discord API rate limit active; counts will refresh shortly.")
            return _unavailable(f"Discord API returned HTTP {res.status_code}; live server counts unavailable.")

        return _unavailable("Official ASRT Discord invite or bot credentials are not configured yet.")
    except httpx.HTTPError:
        return _unavailable("Discord API is currently unreachable; live server counts unavailable.")
    finally:
        if own_client:
            await http.aclose()


async def sync_sim_shepherds_from_discord(
    db: AsyncSession,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    """
    Synchronises Sim Shepherds roster membership strictly from approved ASRT driver records
    and authorised Discord Bot API role inspection. Never fabricates profiles, never overrides
    driver public/private visibility preferences, and fails closed when bot or role ID is missing.
    """
    settings = get_settings()
    bot_token = (settings.discord_bot_token or "").strip()
    guild_id = (settings.discord_guild_id or "").strip()
    state = await get_or_create_integration_state(db)
    now = datetime.now(timezone.utc)

    if not bot_token or not guild_id or not SNOWFLAKE_RE.match(guild_id):
        return {
            "status": "bot_unconfigured",
            "synced_at": now.isoformat(),
            "checked": 0,
            "promoted": 0,
            "removed": 0,
            "unchanged": 0,
            "errors": 0,
            "message": (
                "Sim Shepherds Discord synchronisation requires DISCORD_BOT_TOKEN and a valid "
                "DISCORD_GUILD_ID in server environment variables."
            ),
        }

    ss_role = (
        await db.execute(
            select(DiscordRoleMapping).where(
                DiscordRoleMapping.role_key == "sim_shepherd",
                DiscordRoleMapping.is_active.is_(True),
            )
        )
    ).scalar_one_or_none()
    ss_role_id = (ss_role.discord_role_id or "").strip() if ss_role else ""
    if not ss_role_id or not SNOWFLAKE_RE.match(ss_role_id):
        return {
            "status": "role_id_missing",
            "synced_at": now.isoformat(),
            "checked": 0,
            "promoted": 0,
            "removed": 0,
            "unchanged": 0,
            "errors": 0,
            "message": (
                "Configure the numeric Discord Role Snowflake ID for 'Sim Shepherd' in Admin "
                "Role Mappings before running Discord roster synchronisation."
            ),
        }

    linked_drivers = (
        await db.execute(
            select(DriverProfile).where(DriverProfile.discord_user_id.is_not(None))
            .order_by(DriverProfile.discord_server_verified_at.asc().nullsfirst(), DriverProfile.id)
            .limit(250)
        )
    ).scalars().all()

    own_client = client is None
    http = client or httpx.AsyncClient(timeout=10.0)
    headers = {"Authorization": f"Bot {bot_token}"}
    promoted = 0
    removed = 0
    unchanged = 0
    errors = 0

    try:
        observations: list[tuple[DriverProfile, str, httpx.Response | None]] = []
        for drv in linked_drivers:
            uid = (drv.discord_user_id or "").strip()
            if not SNOWFLAKE_RE.match(uid):
                unchanged += 1
                continue
            try:
                res = await http.get(
                    f"{DISCORD_API_BASE}/guilds/{guild_id}/members/{uid}",
                    headers=headers,
                )
            except httpx.HTTPError:
                res = None
            observations.append((drv, uid, res))

        # Acquire row locks only after network I/O, in a consistent order.
        for drv, uid, res in sorted(observations, key=lambda item: item[0].id):
            if not await _discord_snapshot_current(db, drv):
                unchanged += 1
                continue

            if res is not None and res.status_code == 404:
                # Left server -> revoke guild verification & Sim Shepherds roster status cleanly
                drv.discord_server_member_verified = False
                drv.discord_membership_issue = "not_in_server"
                drv.discord_server_verified_at = None
                if drv.is_sim_shepherd:
                    drv.is_sim_shepherd = False
                    removed += 1
                else:
                    unchanged += 1
                continue

            if res is None or res.status_code != 200:
                drv.discord_server_member_verified = False
                drv.discord_membership_issue = "unavailable"
                errors += 1
                continue

            try:
                member = res.json()
                if str((member.get("user") or {}).get("id", "")) != uid:
                    raise ValueError("Discord member mismatch")
                roles = set(member.get("roles") or [])
            except (ValueError, AttributeError, TypeError):
                drv.discord_server_member_verified = False
                drv.discord_membership_issue = "unavailable"
                errors += 1
                continue
            drv.discord_server_member_verified = True
            drv.discord_membership_issue = ""
            drv.discord_server_verified_at = now
            has_ss_role = ss_role_id in roles and drv.approval_status == "approved"

            if has_ss_role and not drv.is_sim_shepherd:
                drv.is_sim_shepherd = True
                if not drv.sim_shepherd_role:
                    drv.sim_shepherd_role = "Sim Shepherds Driver"
                promoted += 1
            elif not has_ss_role and drv.is_sim_shepherd:
                drv.is_sim_shepherd = False
                removed += 1
            else:
                unchanged += 1

        state.last_sync_at = now
        if errors == 0:
            state.status = "healthy"
            state.last_error = ""
            state.consecutive_failures = 0
        await db.commit()
        return {
            "status": "synced" if errors == 0 else "partial_errors",
            "synced_at": now.isoformat(),
            "checked": len(linked_drivers),
            "promoted": promoted,
            "removed": removed,
            "unchanged": unchanged,
            "errors": errors,
            "message": (
                f"Checked {len(linked_drivers)} Discord-linked drivers: {promoted} added to "
                f"Sim Shepherds, {removed} removed, {unchanged} unchanged, {errors} errors."
            ),
        }
    finally:
        if own_client:
            await http.aclose()
