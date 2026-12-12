# ASRT Platform Deployment Guide

## Hosted test deployment

Use a dedicated Supabase database and Render service for the Netlify branch deploy in `SainiNitin-Dev/ASRT-Test-Depl`. The initial test branch is `progress/netlify-render-staging`.

### 1. Prepare Supabase

Create a fresh test project. In **Integrations → Data API**, turn off **Enable Data API** so the application tables are accessed through FastAPI. From **Connect → Session pooler**, copy the PostgreSQL connection details for port `5432`. Use the username and host Supabase provides. URL-encode the database password if it contains reserved characters. [Supabase connection modes](https://supabase.com/docs/guides/database/connecting-to-postgres) · [Data API settings](https://supabase.com/docs/guides/api/securing-your-api)

### 2. Enable the Netlify test branch

In your Netlify project, open **Project configuration → Developer settings → Continuous deployment → Branches and deploy contexts**. Enable branch deploys for `progress/netlify-render-staging` and copy its stable HTTPS URL. The repository builds Next.js from `apps/web`. Use the stable branch URL for all sign-in tests. [Netlify branch deploys](https://docs.netlify.com/deploy/deploy-types/branch-deploys/)

### 3. Create the Render API

Create a **Web Service** from the same repository and branch. Choose **Docker**, set **Root Directory** to `apps/api`, **Dockerfile Path** to `./Dockerfile`, and **Health Check Path** to `/api/v1/health`. The container runs Alembic before it starts FastAPI. Use the service's environment settings for the following values. [Render web services](https://render.com/docs/web-services)

| Variable | Value |
| --- | --- |
| `ASRT_ENV` | `production` |
| `PORT` | `8000` |
| `WEB_CONCURRENCY` | `1` |
| `FORWARDED_ALLOW_IPS` | `127.0.0.1` |
| `DATABASE_URL` | `postgresql+asyncpg://<USER>:<PASSWORD>@<POOLER_HOST>:5432/postgres?ssl=require` |
| `DATABASE_URL_SYNC` | `postgresql+psycopg://<USER>:<PASSWORD>@<POOLER_HOST>:5432/postgres?sslmode=require` |
| `JWT_SECRET_KEY` | A new random test secret of at least 32 characters |
| `BOOTSTRAP_OWNER_EMAIL`, `BOOTSTRAP_OWNER_PASSWORD` | An email and unique password of at least 12 characters for the test admin |
| `FRONTEND_URL`, `BACKEND_URL`, `CORS_ORIGINS`, `STEAM_OPENID_REALM` | The same stable Netlify branch origin, without a trailing slash |
| `STEAM_OPENID_RETURN_URL` | That Netlify origin followed by `/api/v1/auth/steam/callback` |
| `DISCORD_REDIRECT_URI` | That Netlify origin followed by `/api/v1/auth/discord/callback` |

Use the Render environment panel for all credentials. Add owner-provisioned Discord OAuth and bot settings on Render when ready, and register the exact HTTPS callback in the Discord app. A Steam Web API key is needed for library imports. [Discord configuration](docs/DISCORD_INTEGRATION_SETUP.md)

### 4. Link Netlify to Render and test

Set `API_INTERNAL_URL` in Netlify for the test branch to `https://<render-service>.onrender.com/api/v1`. Use the default **All scopes** so both builds and functions can read the URL. Redeploy the branch. The browser uses `/api/v1` on the same Netlify origin for session cookies and provider callbacks. [Netlify environment variables](https://docs.netlify.com/build/environment-variables/overview/)

1. Open `/api/v1/health` at the Render URL, then at the Netlify branch URL. Both should return HTTP 200 with `database_connected: true` and a PostgreSQL dialect.
2. Open the Netlify homepage and sign in at `/admin` with the test admin account. Reload the page to confirm the session persists.
3. Use a test member to check Steam's callback, Discord linking, and official guild verification after the provider settings are in place. Test on the stable Netlify branch URL.
4. For each update, check the same branch's health and run the workflow changed by that update with test data.

Render's free service sleeps when idle and can lose locally uploaded files on restart. Warm the direct Render health URL before starting an OAuth test. Free Render also blocks standard SMTP ports. The staging setup uses REST refresh for chat when a WebSocket is unavailable. [Render free-service limits](https://render.com/docs/free)

---

## Oracle deployment

**Target Architecture:** Self-hosted Docker Compose stack on Oracle Cloud Always Free (Ampere A1, ARM64), with Caddy automatic free Let's Encrypt HTTPS, PostgreSQL 16, Redis 7, FastAPI, Next.js standalone, and automated backups.  
**Mandatory Recurring Cost:** **\$0.00 / month**

---

## Step 0 — Restore Authorised SSH Connectivity (Owner Action in OCI Console)

Current diagnostic showed `130.210.120.221:22` timing out (your current local public IP is `103.27.51.88`).

1. Open **Oracle Cloud Console -> Compute -> Instances**.
2. Verify the instance is **Running** and confirm its current **Public IP address**.
3. Open the instance's **Subnet -> Security List** (or attached **Network Security Group / NSG**):
   - Add or update the SSH Ingress Rule:
     - **Source CIDR:** `103.27.51.88/32` *(strictly your IP only — NEVER `0.0.0.0/0`)*
     - **IP Protocol:** `TCP`
     - **Destination Port Range:** `22`
   - When ready for public HTTPS:
     - **Source CIDR:** `0.0.0.0/0`, **TCP Port:** `80` (HTTP -> HTTPS redirect & Let's Encrypt challenge)
     - **Source CIDR:** `0.0.0.0/0`, **TCP Port:** `443` (HTTPS)
   - Verify ports `5432` (PostgreSQL), `6379` (Redis), `3000`, and `8000` are **NOT** open in any Security List or NSG!
4. If the instance IP changed, update `HostName` inside `C:\Users\PC\.ssh\config` under `Host arv-pas`.
5. Test connectivity:
   ```powershell
   ssh arv-pas "hostname && uname -m"
   ```

---

## Step 1 — Mandatory Read-Only Server Audit (Before Any Changes)

Never install packages or modify services before inspecting what already exists on the instance:

```bash
scp infra/scripts/audit-oracle.sh arv-pas:/tmp/audit-oracle.sh
ssh arv-pas "bash /tmp/audit-oracle.sh"
```

Review CPU, RAM, disk usage, existing containers, listening ports, and existing apps in `/home/opc`, `/opt`, and `/srv`. Confirm no existing unrelated service is using ports `80` or `443` before proceeding.

---

## Step 2 — Configure Free Subdomain for HTTPS (DuckDNS)

1. Go to https://www.duckdns.org and sign in (free account, zero billing).
2. Create a subdomain (for example: `asrt-platform.duckdns.org`) and point it to your Oracle instance's public IP address.
3. Verify DNS propagation from Windows:
   ```powershell
   Resolve-DnsName asrt-platform.duckdns.org
   ```
4. *(Optional, if your Oracle IP is ephemeral)* Configure `/etc/asrt-duckdns.env` (`chmod 600`) and schedule `infra/scripts/duckdns-update.sh`.

---

## Step 3 — Host Prerequisites (Only If Missing After Step 1 Audit)

If Docker Engine + Docker Compose plugin are not yet installed on Oracle Linux / Ubuntu:
- **Oracle Linux 8/9:** Install official Docker CE (`docker-ce`, `docker-ce-cli`, `containerd.io`, `docker-compose-plugin`) and `sudo systemctl enable --now docker`.
- **Host Firewall (`firewalld` on Oracle Linux):**
  ```bash
  sudo firewall-cmd --permanent --add-service=http
  sudo firewall-cmd --permanent --add-service=https
  sudo firewall-cmd --reload
  ```
- Keep `firewalld` blocking `5432`, `6379`, `3000`, `8000` externally.

---

## Step 4 — Deploy ASRT Platform to `/opt/asrt-platform`

1. Clone or sync the repository to `/opt/asrt-platform` (owned by `opc` or dedicated deploy user).
2. Create production `.env` from `.env.production.example` and lock permissions:
   ```bash
   cd /opt/asrt-platform
   cp .env.production.example .env
   chmod 600 .env
   ```
3. Generate cryptographically strong secrets on the server (never commit `.env`):
   ```bash
   echo "POSTGRES_PASSWORD=$(openssl rand -hex 24)"
   echo "REDIS_PASSWORD=$(openssl rand -hex 24)"
   echo "JWT_SECRET_KEY=$(openssl rand -hex 32)"
   ```
   Populate `ASRT_DOMAIN`, `ACME_EMAIL`, `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `JWT_SECRET_KEY`, and optionally one-time `BOOTSTRAP_OWNER_EMAIL` / `BOOTSTRAP_OWNER_PASSWORD` inside `.env`.
4. Run the deployment script:
   ```bash
   chmod +x infra/scripts/*.sh
   ./infra/scripts/deploy-oracle.sh
   ```

---

## Step 5 — Enable Reboot Persistence & Automated Backups

```bash
# Auto-start stack on server reboot
sudo cp /opt/asrt-platform/infra/systemd/asrt-platform.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable asrt-platform.service

# Daily backups (02:30 UTC) + weekly automated restore drill (Sunday 03:30 UTC)
sudo cp /opt/asrt-platform/infra/cron/asrt-backup.cron /etc/cron.d/asrt-backup
sudo chmod 644 /etc/cron.d/asrt-backup
```

---

## Step 6 — Mandatory Post-Deployment Verification Checklist

Run and record every check before declaring production live:

1. **PostgreSQL Active & Migrated:**
   ```bash
   docker compose exec -T api curl -fsS http://127.0.0.1:8000/api/v1/health
   # Must show: "environment": "production", "database_dialect": "postgresql", "database_connected": true
   ```
2. **Public Ports Locked Down:**
   ```bash
   sudo ss -tulnp
   # Only 22 (IP-restricted), 80, and 443 should be publicly listening.
   ```
3. **Real External HTTPS Check (from Windows PC):**
   ```powershell
   curl.exe -I https://YOUR_DOMAIN
   curl.exe -s https://YOUR_DOMAIN/api/v1/health
   ```
   Verify valid Let's Encrypt certificate (NOT self-signed), HTTP `80` redirects to HTTPS `443`, and HSTS header is present.
4. **Container Restart & Data Persistence Check:**
   ```bash
   docker compose restart postgres api web
   docker compose ps
   ```
5. **Backup & Isolated Restore Drill:**
   ```bash
   sudo /opt/asrt-platform/infra/scripts/backup.sh
   sudo /opt/asrt-platform/infra/scripts/restore-verify.sh
   ```
6. **Reboot Persistence Test:**
   Perform a controlled `sudo reboot` during initial commissioning and verify `docker compose ps` and `https://YOUR_DOMAIN/api/v1/health` recover automatically within 2 minutes.

---

## Routine Security Maintenance

- **Weekly:** Review `/var/log/asrt-restore-verify.log` and `df -h` disk headroom.
- **Monthly:** Run OS security updates (`sudo dnf upgrade --security -y` or `sudo apt upgrade -y`), `docker compose pull` for patched Alpine base images (`postgres:16-alpine`, `redis:7-alpine`, `caddy:2.9-alpine`), and re-run `npm audit` / Python dependency security review.
