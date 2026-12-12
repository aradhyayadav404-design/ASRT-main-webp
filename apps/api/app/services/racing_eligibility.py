from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access_policy import evaluate_access_context
from app.models.drivers import DriverProfile
from app.models.racing import RacingEvent
from app.models.users import User


async def lock_racing_event(db: AsyncSession, event_id: str) -> RacingEvent | None:
    query = select(RacingEvent).where(RacingEvent.id == event_id)
    if db.get_bind().dialect.name == "sqlite":
        # SQLite ignores FOR UPDATE. Acquire its write lock without changing the event timestamp.
        await db.execute(
            update(RacingEvent)
            .where(RacingEvent.id == event_id)
            .values(updated_at=RacingEvent.updated_at)
            .execution_options(synchronize_session=False)
        )
    else:
        query = query.with_for_update()
    return await db.scalar(query)


def racing_registration_block_reason(
    event: RacingEvent,
    user: User,
    driver: DriverProfile,
    *,
    now: datetime,
) -> str | None:
    if not user.is_active:
        return "This driver account is inactive."
    if event.eligibility == "driver":
        return None
    if event.eligibility not in ("verified_member", "sim_shepherd"):
        return "Registration eligibility is unavailable for this race."

    access = evaluate_access_context(user, driver, allow_staff_preview=False, now=now)
    if access.state != "verified_member":
        return "This race requires current verification of your official ASRT Discord membership."
    if event.eligibility == "sim_shepherd" and not driver.is_sim_shepherd:
        return "This race is open to verified Sim Shepherds drivers only."
    return None
