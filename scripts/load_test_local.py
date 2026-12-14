"""Bounded HTTP benchmark. Always creates a disposable database and loopback API.

Run with the API virtual environment. See docs/REPORTS/PERFORMANCE.md for scope.
No URL or user credentials are accepted. PostgreSQL tools are optional.
"""
import argparse
import asyncio
from collections import Counter
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
import json
import logging
from math import ceil
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

import httpx
from sqlalchemy import event, text
import uvicorn

API = Path(__file__).resolve().parents[1] / "apps" / "api"
LEVELS = [25, 50, 100, 250, 500, 1000, 1250, 1500]
PATHS = ["home", "racing/events", "news", "pit-stop/products", "sim-shepherds"]
LOOPBACK = "127.0.0.1"
# Leave headroom for Uvicorn on Windows' default event loop.
MAX_SOCKETS = 200


@contextmanager
def isolated_database(root, pg_bin):
    if pg_bin is None:
        path = (root / "bench.db").as_posix()
        yield f"sqlite+aiosqlite:///{path}", f"sqlite:///{path}", 5
        return

    with socket.socket() as probe:
        probe.bind((LOOPBACK, 0))
        port = probe.getsockname()[1]
    secret = secrets.token_hex(24)
    password = root / "password"
    password.write_text(secret, encoding="ascii")
    db_dir = root / "pg"
    subprocess.run([pg_bin / "initdb", "-D", db_dir, "-U", "bench", "-A", "scram-sha-256",
                    "--no-locale", "-E", "UTF8", f"--pwfile={password}"], check=True, stdout=subprocess.DEVNULL)
    password.unlink()
    pg_ctl = [pg_bin / "pg_ctl", "-D", db_dir, "-w", "-t", "30"]
    subprocess.run([*pg_ctl, "-l", root / "server.log", "-o", f"-p {port} -h {LOOPBACK}", "start"], check=True)
    try:
        suffix = f"bench:{secret}@{LOOPBACK}:{port}/postgres"
        import psycopg
        with psycopg.connect("postgresql://" + suffix) as session:
            maximum = int(session.execute("show max_connections").fetchone()[0])
            pool_limit = min(30, maximum - 4)
            if pool_limit < 1:
                raise RuntimeError("PostgreSQL has no spare connections for this benchmark.")
            print(f"PostgreSQL {session.info.server_version}, max_connections {maximum}, pool cap {pool_limit}")
        yield "postgresql+asyncpg://" + suffix, "postgresql+psycopg://" + suffix, pool_limit
    finally:
        subprocess.run([*pg_ctl, "-m", "fast", "stop"], check=True)


def peak_rss_mib():
    if os.name != "nt":
        import resource
        unit = 1024 ** 2 if sys.platform == "darwin" else 1024
        return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / unit, 1)

    import ctypes
    # PROCESS_MEMORY_COUNTERS starts with two DWORDs followed by SIZE_T fields.
    class Counters(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("faults", ctypes.c_ulong), ("sizes", ctypes.c_size_t * 8)]
    counts = Counters()
    counts.cb = ctypes.sizeof(counts)
    if ctypes.windll.psapi.GetProcessMemoryInfo(ctypes.c_void_p(-1), ctypes.byref(counts), counts.cb):
        return round(counts.sizes[0] / 1024 ** 2, 1)
    return None


async def seed():
    from app.core.database import AsyncSessionLocal
    from app.models import NewsArticle, RacingEvent, CanonicalProduct, Retailer, RetailerOffer

    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as db:
        retailer = Retailer(name="Isolated benchmark", slug="fixture", affiliate_status="approved")
        db.add(retailer)
        await db.flush()
        for i in range(40):
            product = CanonicalProduct(name=f"Fixture {i}", slug=f"p{i}", brand="Fixture", model=str(i),
                                       category="seat", canonical_key=f"bench-{i}", is_published=True)
            product.offers.append(RetailerOffer(retailer_id=retailer.id, external_product_id=str(i),
                                  retailer_title=product.name, price_inr=100+i, availability_status="in_stock",
                                  retailer_product_url="https://example.invalid", offer_status="published"))
            db.add(product)
        for i in range(10):
            db.add(NewsArticle(slug=f"n{i}", title="Benchmark", status="published", published_at=now))
            db.add(RacingEvent(slug=f"e{i}", title="Benchmark", status="upcoming", simulator="acc",
                               starts_at=now+timedelta(days=i+1)))
        await db.commit()


async def run_level(origin, level, rounds):
    from app.core.database import engine

    statuses, durations = Counter(), []
    peak = 0

    def on_checkout(*_):
        nonlocal peak
        peak = max(peak, engine.pool.checkedout())

    async def request(client, i):
        start = perf_counter()
        try:
            result = await client.get("/api/v1/public/" + PATHS[i % len(PATHS)])
            statuses[str(result.status_code)] += 1
        except httpx.HTTPError as exc:
            statuses[type(exc).__name__] += 1
        durations.append((perf_counter() - start) * 1000)

    event.listen(engine.sync_engine, "checkout", on_checkout)
    count = min(level, MAX_SOCKETS)
    limits = httpx.Limits(max_connections=count, max_keepalive_connections=count)
    async with httpx.AsyncClient(base_url=origin, trust_env=False, limits=limits, timeout=8) as client:
        cpu_start, start = process_time(), perf_counter()
        for r in range(rounds):
            await asyncio.gather(*(request(client, i+r) for i in range(level)))
            if statuses["200"] != len(durations) or perf_counter() - start > 15:
                break
        elapsed, cpu = perf_counter()-start, process_time()-cpu_start
        recovery_start = perf_counter()
        health = await client.get("/api/v1/health")
        health.raise_for_status()
        recovery = (perf_counter()-recovery_start) * 1000
    event.remove(engine.sync_engine, "checkout", on_checkout)
    durations.sort()
    async with engine.connect() as db:
        queued = await db.scalar(text("SELECT COUNT(*) FROM notification_deliveries "
                                      "WHERE status IN ('queued', 'processing', 'retrying')"))
    return {
        "tasks": level, "socket_limit": count, "requests": len(durations), "statuses": dict(statuses),
        "seconds": round(elapsed, 2), "req_per_s": round(len(durations) / elapsed, 1),
        **{f"p{p}_ms": round(durations[ceil(p * len(durations)/100)-1], 1) for p in (50,95,99)},
        "cpu_pct_one_core": round(100*cpu/elapsed, 1), "peak_rss_mib": peak_rss_mib(),
        "peak_db_checkouts": peak, "queue_after": queued, "next_health_ms": round(recovery, 1),
    }


async def benchmark(options):
    from app.main import app
    logging.disable(logging.INFO)
    with socket.socket() as sock:
        sock.bind((LOOPBACK, 0))
        origin = f"http://{LOOPBACK}:{sock.getsockname()[1]}"
        config = uvicorn.Config(app, log_config=None, access_log=False, proxy_headers=False, ws="none")
        server = uvicorn.Server(config)
        task = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with asyncio.timeout(25):
                while not server.started:
                    if task.done():
                        await task
                        raise RuntimeError("Local server failed to start.")
                    await asyncio.sleep(0.05)
            await seed()
            async with httpx.AsyncClient(base_url=origin, trust_env=False) as client:
                for path in PATHS:
                    (await client.get("/api/v1/public/" + path)).raise_for_status()
            for level in LEVELS:
                if level > options.max_users:
                    break
                row = await run_level(origin, level, options.rounds)
                print(json.dumps(row), flush=True)
                if (row["statuses"] != {"200": level * options.rounds}
                        or row["p95_ms"] >= 2500 or row["seconds"] >= 15):
                    print("Stopped on errors, time limit or p95 threshold.")
                    break
                await asyncio.sleep(1)
        finally:
            server.should_exit = True
            await task


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pg-bin", type=Path, help="Local folder with initdb, postgres and pg_ctl")
    parser.add_argument("--max-users", type=int, choices=LEVELS, default=100)
    parser.add_argument("--rounds", type=int, choices=range(1, 6), default=3)
    options = parser.parse_args()
    sys.path.insert(0, str(API))
    with TemporaryDirectory(prefix="asrt-bench-") as temp, isolated_database(Path(temp), options.pg_bin) as urls:
        os.environ.update(ASRT_ENV="test", DATABASE_URL=urls[0], DATABASE_URL_SYNC=urls[1],
                          RATE_LIMIT_ENABLED="false", RUN_EMBEDDED_WORKER="false", ENABLE_LOCAL_DEV_AUTH_HELPERS="false",
                          BOOTSTRAP_OWNER_EMAIL="", BOOTSTRAP_OWNER_PASSWORD="", JWT_SECRET_KEY=secrets.token_hex(32),
                          STEAM_WEB_API_KEY="", DISCORD_BOT_TOKEN="", DISCORD_GUILD_ID="", DISCORD_CLIENT_SECRET="",
                          DB_POOL_SIZE=str(min(10, urls[2])), DB_MAX_OVERFLOW=str(max(0, urls[2]-10)))
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], cwd=API, check=True)
        asyncio.run(benchmark(options))


if __name__ == "__main__":
    main()
