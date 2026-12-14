"""
Authorised Multi-Simulator Reflection & Synchronisation Engine.

Validated Official Steam AppIDs:
- Assetto Corsa Competizione (ACC): 805550
- Assetto Corsa (AC, original):     244210
- Le Mans Ultimate (LMU):           2399420
- iRacing (Steam distribution):     266410

Critical Rules:
1. No Hesi is an Assetto Corsa community/activity tag ("no_hesi" under "ac"), NOT a separate Steam game.
2. Never fabricate playtime: if Steam profile/game details are private or unavailable, store
   lifetime_minutes=None and sync_status="private_or_unavailable" (NEVER 0 hours).
3. Never scrape LMU RaceControl or iRacing private pages.
4. Direct iRacing data requires an authorized connector. Never infer access from an ID.
5. Never put self-declared iRacing entries into the verified iRacing directory.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import logging
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.services.steam import STEAM_PLAYER_SUMMARIES_ENDPOINT
from app.models.drivers import (
    DriverProfile,
    DriverProviderSyncJob,
    DriverSimulatorProfile,
)

logger = logging.getLogger("asrt.sim_sync")

STEAM_OWNED_GAMES_ENDPOINT = "https://api.steampowered.com/IPlayerService/GetOwnedGames/v1/"
MANUAL_SYNC_COOLDOWN_SECONDS = 300  # 5 minutes between driver-triggered refreshes

# Official Steam AppIDs validated against Steam Store / SteamDB
STEAM_SIMULATOR_APPIDS: dict[str, int] = {
    "acc": 805550,
    "ac": 244210,
    "lmu": 2399420,
    "iracing": 266410,
}
APPID_TO_SIMULATOR: dict[int, str] = {v: k for k, v in STEAM_SIMULATOR_APPIDS.items()}

SUPPORTED_SIMULATOR_CATALOG = [
    {
        "key": "acc",
        "name": "Assetto Corsa Competizione",
        "short_name": "ACC",
        "steam_appid": 805550,
        "is_community_activity": False,
        "parent_simulator": None,
        "detection_note": "Detected via official Steam Web API when driver's Steam game details are public.",
    },
    {
        "key": "iracing",
        "name": "iRacing",
        "short_name": "iRacing",
        "steam_appid": 266410,
        "is_community_activity": False,
        "parent_simulator": None,
        "detection_note": (
            "Steam AppID 266410 confirms Steam library availability. Direct competitive data is unavailable."
        ),
    },
    {
        "key": "lmu",
        "name": "Le Mans Ultimate",
        "short_name": "LMU",
        "steam_appid": 2399420,
        "is_community_activity": False,
        "parent_simulator": None,
        "detection_note": (
            "Steam playtime reflected where permitted and public. ASRT never scrapes LMU RaceControl."
        ),
    },
    {
        "key": "ac",
        "name": "Assetto Corsa",
        "short_name": "AC",
        "steam_appid": 244210,
        "is_community_activity": False,
        "parent_simulator": None,
        "detection_note": "Assetto Corsa (Steam AppID 244210). Hosts the No Hesi community activity.",
    },
    {
        "key": "no_hesi",
        "name": "No Hesi (Assetto Corsa)",
        "short_name": "No Hesi",
        "steam_appid": None,
        "is_community_activity": True,
        "parent_simulator": "ac",
        "detection_note": (
            "Community/activity association under Assetto Corsa (AC). Never adds hours to ACC, LMU, or iRacing."
        ),
    },
]


@dataclass(frozen=True)
class SteamGameSnapshot:
    simulator: str
    appid: int
    lifetime_minutes: int | None
    recent_2w_minutes: int | None
    last_played_at: datetime | None


@dataclass(frozen=True)
class SteamLibrarySyncResult:
    status: str  # synced | private_or_unavailable | not_configured | error
    games: list[SteamGameSnapshot]
    message: str
    active_simulator: str | None = None


class IRacingProviderAdapter:
    """Direct statistics require a separately authorized connector and driver consent."""

    def get_status(self) -> dict[str, Any]:
        return {
            "provider": "iracing",
            "configured": False,
            "status": "not_connected",
            "message": "ASRT can verify the Steam edition. Direct iRacing ratings and race history are unavailable.",
        }


iracing_adapter = IRacingProviderAdapter()


def is_eligible_for_directory(sim_profile: DriverSimulatorProfile, directory_key: str) -> bool:
    """
    Determines whether a DriverSimulatorProfile provides reliable evidence for a given directory.
    - For ACC / LMU / AC / iRacing: requires ownership_detected=True OR provider_verified OR admin_verified.
      (Manual self_declared selection alone does NOT place a driver into a verified simulator directory!)
    - For No Hesi: requires Assetto Corsa ("ac") reliable association AND "no_hesi" tag in activity_tags_json.
    """
    if sim_profile.verification_source == "Steam Web API":
        refreshed = sim_profile.last_synced_at or sim_profile.created_at
        if refreshed is None or refreshed.replace(tzinfo=timezone.utc) <= datetime.now(timezone.utc) - timedelta(hours=24):
            return False
    reliable = (
        sim_profile.ownership_detected
        or sim_profile.verification_status in ("provider_verified", "verified", "admin_verified")
    )
    if directory_key == "no_hesi":
        tags = [str(t).lower() for t in (sim_profile.activity_tags_json or [])]
        return sim_profile.simulator.lower() == "ac" and reliable and "no_hesi" in tags
    return sim_profile.simulator.lower() == directory_key.lower() and reliable


async def fetch_steam_owned_simulators(
    steam_id_64: str,
    *,
    steam_web_api_key: str,
    http_client: httpx.AsyncClient | None = None,
) -> SteamLibrarySyncResult:
    """
    Queries official Steam IPlayerService/GetOwnedGames/v1 filtered STRICTLY to ASRT's 4 validated
    simulator AppIDs (never downloads entire Steam libraries).
    """
    api_key = (steam_web_api_key or "").strip()
    if not api_key:
        return SteamLibrarySyncResult(
            status="not_configured",
            games=[],
            message=(
                "ASRT has not enabled Steam library checks yet. You can continue and refresh later."
            ),
        )

    params: list[tuple[str, str | int]] = [
        ("steamid", steam_id_64),
        ("include_played_free_games", 1),
        ("include_appinfo", 1),
        ("format", "json"),
    ]
    for idx, appid in enumerate(STEAM_SIMULATOR_APPIDS.values()):
        params.append((f"appids_filter[{idx}]", appid))

    close_client = http_client is None
    client = http_client or httpx.AsyncClient(timeout=10.0)
    try:
        res = await client.get(
            STEAM_OWNED_GAMES_ENDPOINT,
            params=params,
            headers={"x-webapi-key": api_key},
        )
        if res.status_code != 200:
            return SteamLibrarySyncResult(
                status="error",
                games=[],
                message=f"Steam Web API returned HTTP {res.status_code}.",
            )
        payload = res.json().get("response", {})
        # When Steam Game Details are Private, Steam returns {} (no 'game_count' and no 'games')
        if not payload or ("game_count" not in payload and "games" not in payload):
            return SteamLibrarySyncResult(
                status="private_or_unavailable",
                games=[],
                message=(
                    "Steam game details are private or unavailable for this profile. "
                    "Set Steam Privacy -> Game Details to Public to allow automatic simulator detection."
                ),
            )

        raw_games = payload.get("games", []) or []
        snapshots: list[SteamGameSnapshot] = []
        for g in raw_games:
            appid = int(g.get("appid", 0))
            sim_key = APPID_TO_SIMULATOR.get(appid)
            if not sim_key:
                continue
            # Steam hides playtime by omitting or marking disconnected; treat explicit integer as reported
            pt_forever = g.get("playtime_forever")
            pt_2w = g.get("playtime_2weeks")
            rtime_last = g.get("rtime_last_played")
            last_played = (
                datetime.fromtimestamp(int(rtime_last), tz=timezone.utc)
                if rtime_last and int(rtime_last) > 0
                else None
            )
            snapshots.append(
                SteamGameSnapshot(
                    simulator=sim_key,
                    appid=appid,
                    lifetime_minutes=int(pt_forever) if pt_forever is not None else None,
                    recent_2w_minutes=int(pt_2w) if pt_2w is not None else None,
                    last_played_at=last_played,
                )
            )
        active_simulator = None
        if snapshots:
            # Optional presence is limited to the four supported titles and never blocks library import.
            try:
                presence = await client.get(
                    STEAM_PLAYER_SUMMARIES_ENDPOINT,
                    params={"steamids": steam_id_64},
                    headers={"x-webapi-key": api_key},
                    timeout=3.0,
                )
                if presence.status_code == 200:
                    players = presence.json().get("response", {}).get("players", [])
                    for player in players:
                        if str(player.get("steamid")) == steam_id_64:
                            active_simulator = APPID_TO_SIMULATOR.get(int(player.get("gameid") or 0))
            except (httpx.HTTPError, AttributeError, TypeError, ValueError):
                pass
        return SteamLibrarySyncResult(
            status="synced",
            active_simulator=active_simulator,
            games=snapshots,
            message=f"Steam library sync complete ({len(snapshots)} supported simulator(s) detected).",
        )
    except (httpx.HTTPError, AttributeError, TypeError, ValueError, OverflowError, OSError) as exc:
        logger.warning("Steam owned games network error: %s", type(exc).__name__)
        return SteamLibrarySyncResult(
            status="error",
            games=[],
            message="Could not reach Steam Web API. Existing verified records were preserved.",
        )
    finally:
        if close_client:
            await client.aclose()


async def sync_driver_steam_simulators(
    db: AsyncSession,
    driver: DriverProfile,
    *,
    triggered_by: str = "driver_manual",
    enforce_cooldown: bool = True,
    http_client: httpx.AsyncClient | None = None,
) -> DriverProviderSyncJob:
    """
    Runs a rate-limited Steam simulator sync for one driver, updating each simulator independently
    and recording an auditable DriverProviderSyncJob row.
    """
    now = datetime.now(timezone.utc)
    if not driver.steam_id_64 or driver.steam_import_source == "simulated_local_test":
        job = DriverProviderSyncJob(
            driver_id=driver.id,
            provider="steam_library",
            triggered_by=triggered_by,
            status="private_or_unavailable",
            games_detected=0,
            error_message=(
                "Real Steam OpenID account required for Steam Web API library sync."
                if driver.steam_import_source == "simulated_local_test"
                else "No Steam account linked."
            ),
            completed_at=now,
        )
        db.add(job)
        await db.commit()
        await db.refresh(job)
        return job

    if enforce_cooldown and triggered_by == "driver_manual":
        last_job = (
            await db.execute(
                select(DriverProviderSyncJob)
                .where(
                    DriverProviderSyncJob.driver_id == driver.id,
                    DriverProviderSyncJob.provider == "steam_library",
                )
                .order_by(DriverProviderSyncJob.created_at.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        if last_job is not None:
            created = last_job.created_at
            if created.tzinfo is None:
                created = created.replace(tzinfo=timezone.utc)
            if (now - created) < timedelta(seconds=MANUAL_SYNC_COOLDOWN_SECONDS):
                remaining = int(MANUAL_SYNC_COOLDOWN_SECONDS - (now - created).total_seconds())
                raise ValueError(
                    f"Steam refresh rate-limited. Please wait {remaining} seconds before syncing again."
                )

    settings = get_settings()
    result = await fetch_steam_owned_simulators(
        driver.steam_id_64,
        steam_web_api_key=settings.steam_web_api_key,
        http_client=http_client,
    )

    # A disconnect may have completed while awaiting Steam. Never restore provider data after it.
    current_id = await db.scalar(
        select(DriverProfile.steam_id_64).where(DriverProfile.id == driver.id).with_for_update()
    )
    if not current_id or current_id != driver.steam_id_64:
        raise ValueError("Steam connection changed. Please refresh your account.")

    existing_sims = (
        await db.execute(
            select(DriverSimulatorProfile).where(DriverSimulatorProfile.driver_id == driver.id)
        )
    ).scalars().all()
    by_sim = {s.simulator.lower(): s for s in existing_sims}

    if result.status in ("synced", "private_or_unavailable"):
        detected = {snap.simulator for snap in result.games}
        for key, row in by_sim.items():
            if key not in STEAM_SIMULATOR_APPIDS or key in detected:
                continue
            # Clear cached Steam data immediately after privacy changes or removed ownership.
            row.lifetime_minutes = row.recent_2w_minutes = row.last_played_at = row.current_playing = None
            row.ownership_detected = False
            row.sync_status = "not_owned" if result.status == "synced" else result.status
            row.last_synced_at = now
            row.last_sync_error = result.message if result.status != "synced" else ""
            if row.verification_source == "Steam Web API":
                row.verification_status = "unavailable"
        for snap in result.games:
            row = by_sim.get(snap.simulator)
            if row is None:
                row = DriverSimulatorProfile(
                    driver_id=driver.id,
                    simulator=snap.simulator,
                    verification_status="provider_verified",
                    verification_source="Steam Web API",
                    ownership_detected=True,
                    lifetime_minutes=snap.lifetime_minutes,
                    recent_2w_minutes=snap.recent_2w_minutes,
                    last_played_at=snap.last_played_at,
                    sync_status="synced",
                    last_sync_error="",
                    last_synced_at=now,
                )
                db.add(row)
            else:
                row.ownership_detected = True
                # Preserve admin_verified if set; otherwise upgrade to provider_verified
                if row.verification_status != "admin_verified":
                    row.verification_status = "provider_verified"
                    row.verification_source = "Steam Web API"
                row.lifetime_minutes = snap.lifetime_minutes
                row.recent_2w_minutes = snap.recent_2w_minutes
                row.last_played_at = snap.last_played_at
                row.sync_status = "synced"
                row.last_sync_error = ""
                row.last_synced_at = now
            row.current_playing = True if result.active_simulator == snap.simulator else None
    elif result.status in ("error", "not_configured"):
        for row in existing_sims:
            if row.simulator.lower() in STEAM_SIMULATOR_APPIDS:
                row.sync_status = result.status
                row.last_sync_error = result.message
                row.current_playing = None
                # Preserve the last successful verification time so stale data naturally expires.

    job = DriverProviderSyncJob(
        driver_id=driver.id,
        provider="steam_library",
        triggered_by=triggered_by,
        status=result.status,
        games_detected=len(result.games),
        details_json={"simulators": [g.simulator for g in result.games]},
        error_message="" if result.status == "synced" else result.message,
        completed_at=now,
    )
    db.add(job)
    await db.commit()
    await db.refresh(job)
    return job


async def run_staggered_simulator_sync_pass(db: AsyncSession, batch_size: int = 5) -> int:
    """Background worker pass: syncs up to batch_size drivers whose Steam sync is older than 6 hours."""
    settings = get_settings()
    if not settings.steam_web_api_key:
        return 0
    cutoff = datetime.now(timezone.utc) - timedelta(hours=6)
    latest = (
        select(DriverProviderSyncJob.driver_id, func.max(DriverProviderSyncJob.created_at).label("checked"))
        .where(DriverProviderSyncJob.provider == "steam_library")
        .group_by(DriverProviderSyncJob.driver_id)
        .subquery()
    )
    drivers = (await db.scalars(
        select(DriverProfile)
        .outerjoin(latest, latest.c.driver_id == DriverProfile.id)
        .where(
            DriverProfile.steam_id_64.is_not(None),
            DriverProfile.steam_verified_at.is_not(None),
            DriverProfile.steam_import_source != "simulated_local_test",
            (latest.c.checked.is_(None) | (latest.c.checked <= cutoff)),
        )
        .order_by(latest.c.checked.asc().nullsfirst(), DriverProfile.id)
        .limit(batch_size)
    )).all()
    synced = 0
    for drv in drivers:
        try:
            await sync_driver_steam_simulators(db, drv, triggered_by="scheduled", enforce_cooldown=False)
            synced += 1
        except ValueError:
            # A driver disconnected while this batch was running.
            continue
    return synced
