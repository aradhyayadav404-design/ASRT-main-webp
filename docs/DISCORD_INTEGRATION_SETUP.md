# ASRT.co Driver Network — Official Discord Setup, Free Onboarding & Bot Guide

This guide explains how the Owner connects the official ASRT Discord server (`https://discord.gg/PqNvPMYnZ`) to the ASRT platform using **100% free native Discord features and official Discord APIs** — zero Server Boosts, zero paid bots, and zero secrets in source code or Git.

---

## 1. Canonical ASRT Discord Invite (`https://discord.gg/PqNvPMYnZ`)

1. Sign into `/admin` → **Overview & Audit** → **Official ASRT Discord Invite URL**.
2. Confirm `https://discord.gg/PqNvPMYnZ` is saved (changing it here updates every Join Discord CTA across the Homepage, Navbar, Three-Dot Menu, Account Modal, Driver Portal, Membership Prompts, Sim Shepherds, Footer, and Mobile Navigation).
3. Click **Check Invite** to query the official Discord Invite API.
   - **Important:** Never assume an invite is permanent or unlimited until checked in **Discord Server Settings → Invites** (`Expire After: Never`, `Max Number of Uses: No limit`).

---

## 2. Free Native Discord Community Onboarding (Zero Paid Features)

Enable **Community** mode in Discord Server Settings (completely free, no Server Boosts required):

1. **Server Rules Screening (`Rules Screening`):**
   - Enable Membership Screening with clear ASRT clean-racing & respectful-conduct rules so new members accept rules before posting.
2. **Community Onboarding (`Server Settings → Onboarding`):**
   - **Default Channels (Free):** `#welcome`, `#announcements`, `#asrt-rules`, `#general-paddock`, `#driver-verification`.
   - **Optional Free Onboarding Questions:**
     - *"Which simulators do you race?"* → self-assignable cosmetic sim interest tags (`ACC`, `Le Mans Ultimate`, `iRacing`, `Assetto Corsa` / `No Hesi`) — note: these Discord interest tags do **not** bypass Steam Web API simulator verification on the website!
     - *"What brings you to ASRT?"* → Endurance Racing / League Racing / Track Days / Community.
3. **Server Guide / Welcome Screen (Free):**
   - Welcome message instructing new members:
     1. Sign into `ASRT.co` with official Steam OpenID.
     2. Link your Discord account inside Driver Portal → Connected Accounts.
     3. Join this official server so the ASRT bot verifies membership and unlocks State C simulator directories automatically.

---

## 3. Obtaining Official Discord Application, OAuth2 & Bot Credentials

**NEVER paste secrets into source code, chat, or Git.** Place them ONLY in local `E:\ASRT-Platform\apps\api\.env` (or production server environment variables).

1. Open the **Discord Developer Portal** (`https://discord.com/developers/applications`) → **New Application** → name it `ASRT ARC`.
2. **Application ID (`DISCORD_APPLICATION_ID`):**
   - Copy **Application ID** from General Information.
3. **OAuth2 Credentials (`DISCORD_CLIENT_ID`, `DISCORD_CLIENT_SECRET`, `DISCORD_REDIRECT_URI`):**
   - Open **OAuth2** → copy **Client ID** and reset/copy **Client Secret**.
   - Add Redirect URI:
     - Local testing: `http://127.0.0.1:8000/api/v1/auth/discord/callback`
     - Production HTTPS: `https://<your-public-domain>/api/v1/auth/discord/callback`
   - Required OAuth2 scope: **`identify`** ONLY (used strictly to link Discord User ID & username; linking alone NEVER grants State C server-member access).
4. **Bot Token & Privileged Gateway Intents (`DISCORD_BOT_TOKEN`):**
   - Open **Bot** → click **Reset Token** and copy the Bot Token into `DISCORD_BOT_TOKEN`.
   - Under **Privileged Gateway Intents**, enable **SERVER MEMBERS INTENT** (required for `on_member_join`, `on_member_remove`, and member lookups).
5. **Invite the Bot to the Official ASRT Server with Minimal Permissions:**
   - Open **OAuth2 → URL Generator**:
     - Scopes: `bot`
     - Bot Permissions: **`Manage Roles`** and **`View Channels`** ONLY (do **NOT** grant `Administrator`!).
   - Open the generated URL and add the bot to your official ASRT server.
6. **Server / Guild ID (`DISCORD_GUILD_ID`):**
   - In Discord desktop/web settings → **Advanced** → enable **Developer Mode**.
   - Right-click the official ASRT server icon → **Copy Server ID** → set `DISCORD_GUILD_ID`.

---

## 4. Role IDs & Safe Role Hierarchy

1. Open **Server Settings → Roles** in your ASRT server.
2. **CRITICAL HIERARCHY ORDER (Top to Bottom):**
   1. `Owner` / `Administrator` *(above the bot — bot can NEVER touch these)*
   2. `Moderator` *(above the bot — bot can NEVER touch this)*
   3. **`ASRT ARC` (Bot Role)**
   4. `Sim Shepherd` *(Approval-Required — never auto-assigned)*
   5. `Partner`, `Collaborator`, `Sponsor` *(Approval-Required — never auto-assigned)*
   6. `Driver` *(Automatic on verified membership)*
   7. `ASRT Member` *(Automatic on verified membership)*
3. Right-click each role → **Copy Role ID** (17–20 digit numeric Snowflake).
4. Open `/admin` → **Staff, ARC & Health** → **Official ASRT Discord Bot, Guild & Role Mappings**:
   - Paste each Snowflake ID and click **Save ID**.
   - Notice `Moderator` and `Administrator` are permanently locked to **Staff-Only (`Auto-Assign Blocked`)** in both the UI and backend API (`400 Bad Request` if attempted).
5. Click **Test Guild Connection** to verify the bot token, guild ID, and bot role hierarchy position.

---

## 5. Running the Independent ARC Bot Companion Service (Optional / Event-Driven)

The ASRT website operates independently even when the ARC bot is offline. For instant join/leave/rejoin sync:
1. In `/admin` → **Staff, ARC & Health**, generate a scoped ARC Service Token (`drivers:verify`, `events:read`).
2. Run `services/arc-bot/bot.py` with environment variables `DISCORD_BOT_TOKEN`, `DISCORD_GUILD_ID`, `ASRT_API_BASE_URL`, and `ASRT_ARC_SERVICE_TOKEN`.
3. For a linked driver, delivering `member_leave` revokes verified-member access. Delivering a subsequent join refreshes verification. If a delivery fails, use a fresh official-server check to reconcile membership.

See the [ARC API v1 contract](ARC_API_V1.md) for scoped authentication, request examples, and delivery behaviour.
