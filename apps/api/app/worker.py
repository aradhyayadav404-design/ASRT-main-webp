"""
Lightweight Open-Source Background Scheduler & Job Worker.

Runs independently of the public FastAPI web workers:
- Publishes scheduled NewsArticle & SitePage records when scheduled_publish_at <= now.
- Handles event reminders, email outbox, retailer and simulator refreshes.
- Uses pure asyncio + SQLAlchemy (zero paid SaaS queues required; compatible with Redis/ARQ expansion).
- If this worker is stopped, the public website continues operating normally.
"""

import asyncio
from datetime import datetime, timezone
import logging

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import AsyncSessionLocal
from app.models.cms import SitePage
from app.models.content import NewsArticle
from app.models.notifications import WorkerHeartbeat
from app.services.delivery import run_email_pass
from app.services.notifications import run_reminder_pass
from app.services.email_service import run_due_email_campaigns_pass
from app.services.sim_sync import run_staggered_simulator_sync_pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | asrt.worker | %(message)s",
)
logger = logging.getLogger("asrt.worker")


async def run_scheduled_publish_pass() -> int:
    """Publishes any draft/scheduled articles or pages whose scheduled_publish_at has arrived."""
    now = datetime.now(timezone.utc)
    published_count = 0

    async with AsyncSessionLocal() as db:
        articles_res = await db.execute(
            select(NewsArticle).where(
                NewsArticle.status == "scheduled",
                NewsArticle.scheduled_publish_at.is_not(None),
                NewsArticle.scheduled_publish_at <= now,
            )
        )
        for article in articles_res.scalars().all():
            article.status = "published"
            article.published_at = now
            published_count += 1
            logger.info("Published scheduled news article: %s", article.slug)

        pages_res = await db.execute(
            select(SitePage).where(
                SitePage.status == "scheduled",
                SitePage.scheduled_publish_at.is_not(None),
                SitePage.scheduled_publish_at <= now,
            )
        )
        for page in pages_res.scalars().all():
            page.status = "published"
            page.published_at = now
            published_count += 1
            logger.info("Published scheduled site page: %s", page.slug)

        if published_count:
            await db.commit()

    return published_count


async def _run_once(task, interval: int) -> None:
    status, count = "ok", 0
    try:
        if task is run_scheduled_publish_pass:
            count = await task()
        else:
            async with AsyncSessionLocal() as db:
                count = await task(db)
        if count:
            logger.info("%s processed %d items", task.__name__, count)
    except Exception as exc:
        status = "error"
        logger.error("%s failed (%s)", task.__name__, type(exc).__name__)
    try:
        async with AsyncSessionLocal() as db:
            await db.merge(WorkerHeartbeat(
                task=task.__name__, status=status, completed_at=datetime.now(timezone.utc),
                interval_seconds=interval, processed=count or 0,
            ))
            await db.commit()
    except Exception as exc:
        logger.error("Could not save worker heartbeat for %s (%s)", task.__name__, type(exc).__name__)


async def _repeat(task, interval: int) -> None:
    # Keep each provider on its own schedule and connection, including after an outage.
    while True:
        await _run_once(task, interval)
        await asyncio.sleep(interval)


async def worker_loop(interval_seconds: int = 60) -> None:
    from app.services.marketplace import run_due_retailer_sync_pass

    get_settings().validate_production_readiness()
    logger.info("ASRT background scheduler started (interval=%ss)", interval_seconds)
    tasks = (
        run_scheduled_publish_pass, run_reminder_pass, run_due_email_campaigns_pass,
        run_email_pass, run_staggered_simulator_sync_pass, run_due_retailer_sync_pass,
    )
    await asyncio.gather(*(_repeat(task, interval_seconds) for task in tasks))


if __name__ == "__main__":
    asyncio.run(worker_loop())
