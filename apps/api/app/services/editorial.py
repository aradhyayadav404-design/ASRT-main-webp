"""Owner snapshots are private and are never joined into published responses."""
from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from sqlalchemy import func, select

from app.core.config import get_settings
from app.models.cms import StudioRevision
from app.models.drivers import DriverProfile
from app.models.users import User


def store_revision(db, user, resource, content, stage="previous"):
    db.add(StudioRevision(
        resource=resource, stage=stage, content=jsonable_encoder(content), author_id=user.id,
    ))


def media_url(value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    try:
        parsed = urlsplit(value)
        if (parsed.scheme == "https" and parsed.hostname and not parsed.username and not parsed.password
                or value.startswith(("/images/", "/api/v1/public/media/"))):
            if "\\" not in value and ".." not in parsed.path and len(value) <= 512:
                return value
    except ValueError:
        pass
    raise HTTPException(422, "Choose a library asset or an HTTPS image URL.")


def verified_member_ids(now: datetime):
    cutoff = now - timedelta(hours=min(168, get_settings().discord_membership_verification_ttl_hours))
    return (
        select(DriverProfile.id).join(User, User.id == DriverProfile.user_id)
        .where(
            User.is_active.is_(True),
            func.trim(DriverProfile.steam_id_64) != "",
            DriverProfile.steam_verified_at.is_not(None),
            DriverProfile.steam_import_source != "simulated_local_test",
            func.trim(DriverProfile.discord_user_id) != "",
            DriverProfile.discord_server_member_verified.is_(True),
            DriverProfile.discord_server_verified_at > cutoff,
            DriverProfile.discord_server_verified_at <= now,
        )
    )


async def active_member_count(db):
    ids = verified_member_ids(datetime.now(timezone.utc))
    return await db.scalar(select(func.count()).select_from(ids.subquery()))

