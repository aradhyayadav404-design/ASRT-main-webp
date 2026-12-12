# ASRT.co Driver Network — Project Status

- **Last updated** 2026-12-12
- **Merged base** `development` at `0c7adec`, including the local event, guest-experience, and security changes
- **Current milestone** Phase 2 of the owner's master specification, identity and security
- **Completed slices** Verified-member access for Friends and chat, accurate Steam and Discord status, and the ARC API v1 handoff
- **Next slice** Live Steam sign-in and Discord membership verification with owner-provisioned test access

## Phase 1 baseline

**PASS.** The API suite passed all 41 tests with isolated SQLite, and the frontend TypeScript check passed. The restored local preview returned HTTP 200 for the homepage and Owner Admin, and the Driver Portal API returned HTTP 401 for a guest. The local OpenAPI document exposes 160 paths. SQLite contains 47 application tables at Alembic revision `d4a8e2f7c901`. The local calendar has zero published events. Steam OpenID is configured. Live sign-in, Steam library access, and Discord OAuth still need separate verification.

Reviewed the [continuation handover](docs/REPORTS/ASRT_CONTINUATION_HANDOVER.md), [visual acceptance report](docs/REPORTS/MASTER_PLATFORM_FINAL_REPORT.md), [driver network report](docs/REPORTS/NETWORK_SOCIAL_MARKETPLACE_REPORT.md), [API router](apps/api/app/api/v1/router.py), and [schema](apps/api/alembic/versions). The owner's implementation order in §29 supersedes the earlier image-generation milestone. Keep the approved Split-Apex identity and interim images while legitimate replacement artwork is pending.

## Implementation order

| Phase | Status | Current baseline and next work |
| --- | --- | --- |
| 2. Identity and security | PARTIAL | Steam sign-in, signed callbacks, and server-side access checks for directories, Friends, and private chat exist. Connected Accounts displays the current state and Discord verification expiry. Verify the live account flow and coordinate Steam reconnect and recovery behaviour with the owner. |
| 3. Discord membership and ARC API | PARTIAL | The [ARC API v1 contract](docs/ARC_API_V1.md) is documented. Local tests confirm join, leave, and rejoin change the driver's access. Live verification against the official server needs owner-provisioned Discord configuration and a tester. |
| 4. Simulator and Driver Network | PARTIAL | Automatic simulator detection, directories, profiles, friend requests, and chat exist. Validate Steam library access with the ASRT-owned key and refine per-simulator details and provider status. |
| 5. Events and notifications | PARTIAL | Owner Studio supports timed events, per-race eligibility, roster confirmation, and waitlist promotion when a seat is free. The Driver Portal receives entry confirmations, manual reminders for seated drivers, and race change and cancellation notices for current entrants. Email and Discord delivery still need coordination with the owner. |
| 6. Pit Shop | PARTIAL | Import, affiliate tracking, test data isolation, visibility, and brand and INR price filters exist. Verify refresh and stale handling with an approved retailer feed. |
| 7. Owner Studio | PARTIAL | Owner sign-in, content tools, banner publishing, and rollback exist. The desktop, tablet, and mobile banner previews use the same hero component as the public homepage and display the current draft and CMS copy. |
| 8. ARC integration | BLOCKED | The owner is developing the bot separately. Joint testing needs a bot instance, a scoped service token, and official ASRT Discord configuration. |
| 9. Quality and scale | PARTIAL | Local regression suite passes. Actual phone testing over mobile data, end-to-end accessibility and performance measurements, sustained load testing, and a PostgreSQL restore test remain open. |
| 10. Oracle preparation | BLOCKED | Container configuration exists. PostgreSQL container staging remains unverified. Public deployment and DNS cutover require the owner's explicit approval. |

### Friends and private chat

**PASS (local).** Friends and private chat require verified Steam identity and current ASRT Discord membership. An open chat connection rechecks access while idle and before delivering a private update. Steam-only drivers retain their personal portal. All 45 API tests passed, including guest and Steam-only denial, verified delivery, verification expiry, and revocation through the scoped ARC membership API. [Social routes](apps/api/app/api/v1/social.py) · [Shared access policy](apps/api/app/core/access_policy.py) · [Access tests](apps/api/tests/test_social_and_chat.py)

### Connected Accounts

**PASS (local).** The portal distinguishes Steam sign-in verification from library access and Discord linking from ASRT guild membership. It displays verification timestamps and changes to **Verification expired** at the membership deadline. The full suite passed all 47 API tests, including the exact expiry cutoff and Discord roster timestamp persistence. TypeScript passed, and a browser test with an isolated fixture observed the open page change from **Verified** to **Verification expired** without a reload. Live provider verification needs a tester and owner-managed Discord app and bot configuration. [Account status tests](apps/api/tests/test_driver_portal_account_status.py) · [Discord configuration](docs/DISCORD_INTEGRATION_SETUP.md)

### ARC API v1 handoff

**PASS (local contract).** The full suite passed all 47 API tests. Tests verify that a read-only service token cannot change membership, a configured-guild mismatch is rejected, events for unlinked accounts leave driver records alone, and the companion's join, leave, and join-again sequence changes Friends access. The local Steam sign-in endpoint returned an HTTP 302 redirect to Steam OpenID. Live sign-in completion and Discord linking and membership checks are pending. [ARC API v1](docs/ARC_API_V1.md) · [Lifecycle tests](apps/api/tests/test_discord_bot_and_master_integration.py)

Later owner inputs include Steam and Discord configuration, approved email senders and retailer feeds, and staging access. Coordinate changes to shared identity, membership, or notifications with the owner under §32.

---

## Prior visual baseline, 2026-12-09
- **New Original ASRT Brand Identity & Favicon:** Evaluated 3 original vector concepts; implemented the architectural 16° **Split-Apex `A` Monogram + Custom Vector `ASRT` Wordmark** (`AsrtBrandMark.tsx`, `app/icon.svg`) natively transparent on dark & light surfaces with zero shields, wings, speed lines, gradients, or `"Driver Network"` clutter.
- **Official Game Screenshots & Official Developer Logos:** Genuine Steam Store 1920×1080 screenshots and official transparent developer logos (`acc-logo.svg`, `lmu-logo.svg`, `iracing-logo.png`, `ac-logo.svg`) live in **Sim Racing Titles** with transparent copyright attribution.
- **Real Sim-Racing Hardware & 5-Destination Bento:** Replaced artificial AI hardware with verified real CC BY-SA 4.0 wheel macro photography (`pitshop-hardware-real.jpg`), upgraded `/pit-shop` empty state with an authentic 8-category real-equipment showcase (zero fake products), and built a distinct 5-destination **Explore ASRT** bento grid (`Drivers`, `ASRT Network`, `Sim Shepherds`, `Racing & Events`, `ASRT.co Pit Shop`).
- **Tests & Live Verification:** **36/36 `pytest` passing**, **`0` npm vulnerabilities**, **`0` TypeScript errors**, **`28/28` Next.js routes**, **0 console/hydration/network errors**, and **0px overflow** across Desktop (`1440×900`), Tablet (`768×1024`), and Mobile (`390×844`) (`docs/REPORTS/MASTER_PLATFORM_FINAL_REPORT.md`).

---

## Running local preview
- **Website:** `http://127.0.0.1:3000`
- **FastAPI Backend:** `http://127.0.0.1:8000/api/v1/health`
- **Exact Monthly Mandatory Cost:** **\$0.00 / month**
