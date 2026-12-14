"""
Genuine Official Steam OpenID 2.0 Authentication & Steam Web API Public Profile Importer.

Security & Honesty Guarantees:
1. Never requests, touches, or stores Steam passwords.
2. Always verifies OpenID assertions server-to-server via POST https://steamcommunity.com/openid/login
   with openid.mode=check_authentication.
3. Validates SteamID64 format strictly via regex (^https?://steamcommunity.com/openid/id/(\\d{17})$).
4. Imports ONLY publicly permitted fields from official ISteamUser/GetPlayerSummaries/v2 when
   STEAM_WEB_API_KEY is configured server-side; never invents private info, game ownership, or stats.
"""

from dataclasses import dataclass
import hashlib
import logging
import re
from typing import Mapping
from urllib.parse import urlencode

import httpx

logger = logging.getLogger("asrt.steam")

STEAM_OPENID_ENDPOINT = "https://steamcommunity.com/openid/login"
STEAM_PLAYER_SUMMARIES_ENDPOINT = (
    "https://api.steampowered.com/ISteamUser/GetPlayerSummaries/v2/"
)
STEAM_CLAIMED_ID_PATTERN = re.compile(
    r"^https?://steamcommunity\.com/openid/id/(\d{17})$"
)


class SteamAuthError(Exception):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def steam_reconnect_hash(steam_id_64: str) -> str:
    """Stable lookup only. Authentication still requires a fresh verified Steam assertion."""
    return hashlib.sha256(f"asrt:steam:reconnect:v1:{steam_id_64}".encode("ascii")).hexdigest()


@dataclass(frozen=True)
class SteamPublicProfile:
    steam_id_64: str
    profile_url: str
    display_name: str
    avatar_url: str
    country_code: str
    import_source: str  # "steam_web_api" | "steam_openid"
    notes: str


def build_steam_openid_redirect_url(*, return_to: str, realm: str) -> str:
    params = {
        "openid.ns": "http://specs.openid.net/auth/2.0",
        "openid.mode": "checkid_setup",
        "openid.return_to": return_to,
        "openid.realm": realm,
        "openid.identity": "http://specs.openid.net/auth/2.0/identifier_select",
        "openid.claimed_id": "http://specs.openid.net/auth/2.0/identifier_select",
    }
    return f"{STEAM_OPENID_ENDPOINT}?{urlencode(params)}"


def extract_steam_id_64(claimed_id: str | None) -> str:
    if not claimed_id:
        raise SteamAuthError("missing_claimed_id", "Steam response did not include a claimed_id.")
    match = STEAM_CLAIMED_ID_PATTERN.match(claimed_id.strip())
    if not match:
        raise SteamAuthError("invalid_steam_id", "Steam claimed_id format is invalid.")
    return match.group(1)


async def verify_steam_openid_callback(
    query_params: Mapping[str, str],
    *,
    http_client: httpx.AsyncClient | None = None,
) -> str:
    """
    Validates a Steam OpenID 2.0 callback server-side and returns the verified 17-digit SteamID64.
    Raises SteamAuthError on cancel, invalid payload, failed signature verification, or Steam outage.
    """
    mode = query_params.get("openid.mode", "")
    if mode == "cancel":
        raise SteamAuthError("cancelled", "Steam sign-in was cancelled by the user.")
    if mode != "id_res":
        raise SteamAuthError("invalid_mode", f"Unexpected Steam OpenID mode '{mode}'.")

    steam_id_64 = extract_steam_id_64(query_params.get("openid.claimed_id"))

    # Forward all openid.* parameters back to Steam with openid.mode=check_authentication
    verify_payload = {
        k: v for k, v in query_params.items() if k.startswith("openid.")
    }
    verify_payload["openid.mode"] = "check_authentication"

    close_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=10.0)
    try:
        response = await client.post(STEAM_OPENID_ENDPOINT, data=verify_payload)
        if response.status_code != 200:
            raise SteamAuthError(
                "steam_unavailable",
                f"Steam OpenID verification returned HTTP {response.status_code}.",
            )
        body = response.text
        if "is_valid:true" not in body.splitlines():
            raise SteamAuthError(
                "invalid_signature",
                "Steam OpenID cryptographic signature validation failed.",
            )
    except SteamAuthError:
        raise
    except httpx.HTTPError as exc:
        logger.warning("Steam OpenID verification network error: %s", type(exc).__name__)
        raise SteamAuthError(
            "steam_network_error",
            "Could not reach Steam OpenID service to verify login. Please try again.",
        ) from exc
    finally:
        if close_client:
            await client.aclose()

    return steam_id_64


async def fetch_steam_public_profile(
    steam_id_64: str,
    *,
    steam_web_api_key: str,
    http_client: httpx.AsyncClient | None = None,
) -> SteamPublicProfile:
    """
    Imports permitted public Steam profile fields via official ISteamUser/GetPlayerSummaries/v2
    when STEAM_WEB_API_KEY is configured server-side. Falls back cleanly to verified OpenID identity.
    """
    canonical_url = f"https://steamcommunity.com/profiles/{steam_id_64}"
    api_key = (steam_web_api_key or "").strip()

    if not api_key:
        return SteamPublicProfile(
            steam_id_64=steam_id_64,
            profile_url=canonical_url,
            display_name="",
            avatar_url="",
            country_code="",
            import_source="steam_openid",
            notes=(
                "Verified SteamID64 via Steam OpenID 2.0. Set STEAM_WEB_API_KEY in backend .env "
                "to enable official Steam public display name & avatar import."
            ),
        )

    close_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=8.0)
    try:
        res = await client.get(
            STEAM_PLAYER_SUMMARIES_ENDPOINT,
            params={"steamids": steam_id_64},
            headers={"x-webapi-key": api_key},
        )
        if res.status_code != 200:
            raise httpx.HTTPError(f"HTTP {res.status_code}")
        players = res.json().get("response", {}).get("players", [])
        if not players:
            return SteamPublicProfile(
                steam_id_64=steam_id_64,
                profile_url=canonical_url,
                display_name="",
                avatar_url="",
                country_code="",
                import_source="steam_openid",
                notes="SteamID64 verified; Steam Web API returned no public player summary.",
            )
        player = players[0]
        if str(player.get("steamid", steam_id_64)) != steam_id_64:
            raise ValueError("Unexpected Steam player ID")
        return SteamPublicProfile(
            steam_id_64=steam_id_64,
            profile_url=player.get("profileurl") or canonical_url,
            display_name=(player.get("personaname") or "")[:120],
            avatar_url=(player.get("avatarfull") or player.get("avatarmedium") or "")[:512],
            country_code=(player.get("loccountrycode") or "")[:8],
            import_source="steam_web_api",
            notes="Verified via Steam OpenID 2.0 + public profile summary imported from official Steam Web API.",
        )
    except Exception as exc:
        logger.warning("Steam Web API profile import unavailable: %s", type(exc).__name__)
        return SteamPublicProfile(
            steam_id_64=steam_id_64,
            profile_url=canonical_url,
            display_name="",
            avatar_url="",
            country_code="",
            import_source="steam_openid",
            notes="SteamID64 verified via OpenID 2.0; Steam Web API summary temporarily unavailable.",
        )
    finally:
        if close_client:
            await client.aclose()
