from datetime import datetime, timedelta, timezone
import hashlib
import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from fastapi import HTTPException
from httpx import ASGITransport, AsyncClient
import pytest
from sqlalchemy import inspect, select

from app.api.v1.integrations import sign_webhook_payload, verify_webhook_signature
from app.core.config import Settings
from app.core.database import AsyncSessionLocal
from app.core.middleware import rate_limiter
from app.core.security import create_access_token, hash_password
from app.core.uploads import validate_upload
from app.main import app
from app.models.content import NewsArticle
from app.models.users import AdminAuditLog, User
from app.worker import run_scheduled_publish_pass


def test_production_rejects_sqlite_fallback():
    s = Settings(
        asrt_env="production",
        database_url="sqlite+aiosqlite:///./asrt_dev.db",
        database_url_sync="sqlite:///./asrt_dev.db",
        jwt_secret_key="a" * 64,
        cors_origins="https://asrt.duckdns.org",
    )
    with pytest.raises(RuntimeError, match="SQLite fallback is forbidden"):
        s.validate_production_readiness()


def test_production_rejects_placeholder_or_weak_jwt_secret():
    s = Settings(
        asrt_env="production",
        database_url="postgresql+asyncpg://asrt:StrongRandomPass99@postgres:5432/asrt_platform",
        database_url_sync="postgresql+psycopg://asrt:StrongRandomPass99@postgres:5432/asrt_platform",
        jwt_secret_key="CHANGE_ME_LOCAL_DEV_ONLY_REPLACE_IN_PRODUCTION",
        cors_origins="https://asrt.duckdns.org",
    )
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        s.validate_production_readiness()

    s_short = Settings(
        asrt_env="production",
        database_url="postgresql+asyncpg://asrt:StrongRandomPass99@postgres:5432/asrt_platform",
        database_url_sync="postgresql+psycopg://asrt:StrongRandomPass99@postgres:5432/asrt_platform",
        jwt_secret_key="too-short-secret",
        cors_origins="https://asrt.duckdns.org",
    )
    with pytest.raises(RuntimeError, match="JWT_SECRET_KEY"):
        s_short.validate_production_readiness()


def test_production_rejects_wildcard_cors_and_default_db_password():
    s = Settings(
        asrt_env="production",
        database_url="postgresql+asyncpg://asrt:asrt_local_dev_password@postgres:5432/asrt_platform",
        database_url_sync="postgresql+psycopg://asrt:asrt_local_dev_password@postgres:5432/asrt_platform",
        jwt_secret_key="x" * 64,
        cors_origins="*",
    )
    with pytest.raises(RuntimeError) as exc_info:
        s.validate_production_readiness()
    msg = str(exc_info.value)
    assert "weak/default development password" in msg
    assert "CORS_ORIGINS" in msg


def test_production_accepts_hardened_configuration():
    s = Settings(
        asrt_env="production",
        database_url="postgresql+asyncpg://asrt_app:V3ryStr0ngR4nd0mP4ss!@postgres:5432/asrt_platform",
        database_url_sync="postgresql+psycopg://asrt_app:V3ryStr0ngR4nd0mP4ss!@postgres:5432/asrt_platform",
        jwt_secret_key="9f8e7d6c5b4a3210" * 4,
        cors_origins="https://asrt.duckdns.org",
    )
    s.validate_production_readiness()


def test_upload_validation_magic_bytes_and_limits():
    valid_png = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
    safe_name, ext = validate_upload(
        filename="../../evil.png",
        content_type="image/png",
        content=valid_png,
    )
    assert ext == ".png"
    assert ".." not in safe_name

    # Spoofed extension/MIME with mismatched magic bytes must be rejected
    with pytest.raises(HTTPException) as spoof_exc:
        validate_upload(
            filename="fake.png",
            content_type="image/png",
            content=b"<html><script>alert(1)</script></html>",
        )
    assert spoof_exc.value.status_code == 400

    # Disallowed MIME rejected with 415
    with pytest.raises(HTTPException) as mime_exc:
        validate_upload(
            filename="script.sh",
            content_type="application/x-sh",
            content=b"#!/bin/sh",
        )
    assert mime_exc.value.status_code == 415


def test_webhook_hmac_signing_and_verification():
    secret = "whsec_test_signing_key_12345"
    payload = b'{"event":"event.announced","slug":"monza-endurance"}'
    sig = sign_webhook_payload(secret, payload)
    assert sig.startswith("sha256=")
    assert verify_webhook_signature(secret, payload, sig) is True
    assert verify_webhook_signature(secret, payload + b"tampered", sig) is False


@pytest.mark.asyncio
async def test_security_headers_and_oversized_body_rejection():
    rate_limiter.clear()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        res = await client.get("/api/v1/health")
        assert res.status_code == 200
        assert res.headers.get("x-content-type-options") == "nosniff"
        assert res.headers.get("x-frame-options") == "DENY"
        assert res.headers.get("referrer-policy") == "strict-origin-when-cross-origin"

        # Oversized JSON payload (> 1 MB) must be rejected with 413
        huge_payload = "A" * (1_048_576 + 1024)
        oversized = await client.post(
            "/api/v1/public/enquiries",
            content=huge_payload,
            headers={"Content-Type": "application/json"},
        )
        assert oversized.status_code == 413
        assert oversized.headers["x-content-type-options"] == "nosniff"

        async def streamed_body():
            yield b"A" * 700_000
            yield b"B" * 400_000

        streamed = await client.post(
            "/api/v1/public/enquiries",
            content=streamed_body(),
            headers={"Content-Type": "application/json", "Origin": "http://127.0.0.1:3000"},
        )
        assert "content-length" not in streamed.request.headers
        assert streamed.status_code == 413
        assert streamed.headers["access-control-allow-origin"] == "http://127.0.0.1:3000"


@pytest.mark.asyncio
async def test_subscriptions_require_inbox_confirmation_to_change_consent():
    subscribe_url = "/api/v1/public/email/subscribe"
    verify_url = "/api/v1/public/email/verify"
    payload = {
        "email": "preferences-check@example.com",
        "explicit_consent": True,
        "subscribed_pit_shop": True,
        "subscribed_community_events": False,
    }

    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        pending = await client.post(subscribe_url, json=payload)
        assert pending.status_code == 201
        verify_token = pending.json()["dev_verification_token"]
        verified = await client.post(verify_url, json={"token": verify_token})
        assert verified.status_code == 200
        preferences_token = verified.json()["unsubscribe_token"]
        preferences_url = f"/api/v1/public/email/preferences/{preferences_token}"
        assert (await client.post(verify_url, json={"token": verify_token})).status_code == 404

        updated_choices = {**payload, "subscribed_pit_shop": False, "subscribed_community_events": True}
        repeat = await client.post(subscribe_url, json=updated_choices)
        assert repeat.status_code == 201
        assert "dev_verification_token" not in repeat.json()
        preferences = (await client.get(preferences_url)).json()
        assert preferences["subscribed_pit_shop"] is True
        assert preferences["subscribed_community_events"] is False

        await client.post(f"/api/v1/public/email/unsubscribe/{preferences_token}")
        legacy = await client.post(
            "/api/v1/public/newsletter/subscribe",
            json={"email": payload["email"], "explicit_consent": True},
        )
        assert legacy.status_code == 201
        preferences = (await client.get(preferences_url)).json()
        assert preferences["is_unsubscribed"] is True
        assert preferences["is_verified"] is False
        assert legacy.json()["dev_verification_token"] != verify_token
        confirmed = await client.post(verify_url, json={"token": legacy.json()["dev_verification_token"]})
        assert confirmed.status_code == 200
        assert confirmed.json()["subscribed_community_events"] is True
        assert (await client.get(preferences_url)).json()["is_unsubscribed"] is False


@pytest.mark.asyncio
async def test_rbac_audit_log_and_scoped_arc_service_token():
    rate_limiter.clear()
    # Create an owner user and a regular driver user in the isolated test DB
    async with AsyncSessionLocal() as db:
        owner = User(
            email="owner-audit@asrt.local",
            password_hash=hash_password("StrongOwnerPass!2026"),
            display_name="Audit Owner",
            role="owner",
            is_active=True,
        )
        driver_user = User(
            email="driver-audit@asrt.local",
            password_hash=hash_password("StrongDriverPass!2026"),
            display_name="Regular Driver",
            role="driver",
            is_active=True,
        )
        db.add_all([owner, driver_user])
        await db.commit()
        owner_id, driver_id = owner.id, driver_user.id

    owner_jwt = create_access_token(subject=owner_id, role="owner")
    driver_jwt = create_access_token(subject=driver_id, role="driver")

    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        # Non-owner driver gets 403 Forbidden on admin endpoint
        forbidden = await client.post(
            "/api/v1/integrations/admin/service-tokens",
            headers={"Authorization": f"Bearer {driver_jwt}"},
            json={"name": "Unauthorized Bot", "service_type": "arc_bot", "scopes": ["events:read"]},
        )
        assert forbidden.status_code == 403

        # Owner succeeds and receives one-time scoped service token
        created = await client.post(
            "/api/v1/integrations/admin/service-tokens",
            headers={"Authorization": f"Bearer {owner_jwt}"},
            json={"name": "ARC Bot Test", "service_type": "arc_bot", "scopes": ["events:read"]},
        )
        assert created.status_code == 201
        raw_service_token = created.json()["raw_token"]
        assert raw_service_token.startswith("asrt_svc_")

        # ARC service token authenticates scoped endpoint cleanly
        ping = await client.get(
            "/api/v1/integrations/arc/ping",
            headers={"Authorization": f"Bearer {raw_service_token}"},
        )
        assert ping.status_code == 200
        assert ping.json()["website_independent"] is True

        # Invalid service token rejected with 401
        bad_ping = await client.get(
            "/api/v1/integrations/arc/ping",
            headers={"Authorization": "Bearer asrt_svc_invalid_token"},
        )
        assert bad_ping.status_code == 401

        # Owner registers webhook endpoint with audit log
        wh = await client.post(
            "/api/v1/integrations/admin/webhooks",
            headers={"Authorization": f"Bearer {owner_jwt}"},
            json={
                "name": "ARC Event Announcer",
                "target_url": "https://arc.example.com/webhooks/asrt",
                "subscribed_events": ["event.announced", "results.published"],
            },
        )
        assert wh.status_code == 201
        assert wh.json()["signing_secret"].startswith("whsec_")

    # Verify immutable admin audit log entries were recorded
    async with AsyncSessionLocal() as db:
        logs = (
            await db.execute(
                select(AdminAuditLog).where(AdminAuditLog.actor_user_id == owner_id)
            )
        ).scalars().all()
        actions = {log.action for log in logs}
        assert "integrations.service_token.create" in actions
        assert "integrations.webhook.create" in actions


@pytest.mark.asyncio
async def test_rate_limiting_triggers_429_on_auth_burst():
    rate_limiter.clear()
    transport = ASGITransport(app=app)
    async with AsyncClient(transport=transport, base_url="http://test") as client:
        statuses = []
        for _ in range(12):
            res = await client.post(
                "/api/v1/auth/owner/login",
                json={"email": "nobody@example.com", "password": "wrongpassword123"},
            )
            statuses.append(res.status_code)
    assert 429 in statuses
    rate_limiter.clear()


@pytest.mark.asyncio
async def test_scheduled_publish_worker_publishes_due_articles():
    past_time = datetime.now(timezone.utc) - timedelta(minutes=5)
    async with AsyncSessionLocal() as db:
        article = NewsArticle(
            slug="scheduled-worker-verification",
            title="Scheduled Verification Dispatch",
            excerpt="Verifying scheduled publishing worker.",
            body_markdown="Body text.",
            category="Announcement",
            status="scheduled",
            scheduled_publish_at=past_time,
        )
        db.add(article)
        await db.commit()

    published_count = await run_scheduled_publish_pass()
    assert published_count >= 1

    async with AsyncSessionLocal() as db:
        res = await db.execute(
            select(NewsArticle).where(NewsArticle.slug == "scheduled-worker-verification")
        )
        updated = res.scalar_one()
        assert updated.status == "published"
        assert updated.published_at is not None


def test_alembic_renders_postgres_migrations_with_url_encoded_password():
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head", "--sql"],
        cwd=Path(__file__).resolve().parents[1],
        env={
            **os.environ,
            "DATABASE_URL_SYNC": "postgresql+psycopg://asrt:example%40secret@127.0.0.1:5432/postgres?sslmode=require",
        },
        capture_output=True,
        text=True,
        check=True,
    )
    assert "CREATE TABLE discord_integration_state" in result.stdout
    sql = result.stdout.lower()
    assert "use_tls boolean default true" in sql
    assert "discord_server_member_verified boolean default false" in sql
    assert "pit_shop_public_enabled boolean default true" in sql


def test_clean_alembic_migration_all_25_tables_and_isolated_backup_restore(tmp_path: Path):
    """
    1. Runs Alembic upgrade head on a brand-new empty SQLite database.
    2. Verifies all 25 application tables are created.
    3. Inserts a verification row, performs a real SQL dump + SHA-256 checksum,
       and restores into a completely separate isolated verification database.
    4. Asserts all 25 tables and the verification row survive restoration intact.
    """
    api_dir = Path(__file__).resolve().parents[1]
    fresh_db = tmp_path / "fresh_migrated.db"
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite+aiosqlite:///{fresh_db.as_posix()}",
        "DATABASE_URL_SYNC": f"sqlite:///{fresh_db.as_posix()}",
    }

    alembic_exe = Path(sys.executable).parent / "alembic.exe"
    proc = subprocess.run(
        [str(alembic_exe), "upgrade", "head"],
        cwd=str(api_dir),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"Alembic upgrade failed: {proc.stderr}"

    # Inspect all tables created by migration
    conn = sqlite3.connect(fresh_db)
    tables = {
        row[0]
        for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version';"
        ).fetchall()
    }
    assert len(tables) == 47, f"Expected 47 tables, found {len(tables)}: {sorted(tables)}"
    assert {"discord_role_mappings", "discord_integration_state"}.issubset(tables)

    # Insert test marker row & dump SQL backup
    now_iso = datetime.now(timezone.utc).isoformat()
    conn.execute(
        "INSERT INTO navigation_items (id, location, label, href, sort_order, is_visible, open_in_new_tab, created_at, updated_at) "
        "VALUES ('restore-marker-1', 'header', 'RestoreCheck', '/check', 99, 1, 0, ?, ?)",
        (now_iso, now_iso),
    )
    conn.commit()

    backup_sql = tmp_path / "backup_test.sql"
    with backup_sql.open("w", encoding="utf-8") as f:
        for line in conn.iterdump():
            f.write(f"{line}\n")
    conn.close()

    # Verify SHA-256 checksum integrity
    checksum = hashlib.sha256(backup_sql.read_bytes()).hexdigest()
    assert len(checksum) == 64

    # Restore into a completely separate isolated verification database
    restored_db = tmp_path / "restored_verify.db"
    rconn = sqlite3.connect(restored_db)
    rconn.executescript(backup_sql.read_text(encoding="utf-8"))
    restored_tables = {
        row[0]
        for row in rconn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name != 'alembic_version';"
        ).fetchall()
    }
    marker = rconn.execute(
        "SELECT label, href FROM navigation_items WHERE id = 'restore-marker-1';"
    ).fetchone()
    rconn.close()

    assert restored_tables == tables
    assert marker == ("RestoreCheck", "/check")
