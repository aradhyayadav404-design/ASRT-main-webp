# ASRT notifications and delivery API v1

Owner Studio controls announcements, email identities, approval, scheduling and recovery. Drivers manage their address and channel preferences in their own portal. ARC runs as an independent client. The site and email worker continue to run while the bot is offline.

## Set up the worker

1. Configure the API and worker with the same database, HTTPS `FRONTEND_URL`, strong `JWT_SECRET_KEY` and a stable dedicated `CREDENTIALS_ENCRYPTION_KEY`. SMTP secrets use encrypted storage. Omitting the dedicated key uses the JWT secret as the encryption seed. Changing the seed requires re-entering saved credentials. Keep all secrets on the server.
2. In the API environment under `apps/api`, run `alembic upgrade head` before starting the application. The notification tables start at `a1ea541dc901` and worker status requires `e1ea541dc905`.
3. Run one persistent `python -m app.worker` process. For a single-process deployment, setting `RUN_EMBEDDED_WORKER=true` on the API can run it in process. Use only one mode. The embedded worker stops when the API sleeps or restarts. A sleeping host can miss race reminders.
4. In **Owner Studio → Notifications**, refresh after the first pass. Expect six recent task reports covering scheduled pages and news, race reminders, scheduled campaigns, email handoff, Steam sync and retailer sync. Each task uses its own database session and waits 60 seconds between passes. The worker records completion time, status and processed count in `worker_heartbeats`. A failed task is retried on the next pass. A report older than three intervals is stale. Inspect process logs, database connectivity and long-running provider requests if a report is missing or stale. A successful pass can process zero items.

## Set up email

In the owner email controls configure `community_events` and `pit_shop` separately. Use each approved From address, reply address and relay settings. Save, send a test to a consenting tester, check receipt, enable **Active** and save again. Changing relay details or credentials requires another successful test. Changing the host or port clears the stored password. The API never returns the saved password.

An existing organization's SMTP account or free relay tier can work for low volume subject to the provider's verified sender, rate and daily limits. A self-hosted relay such as Postfix requires server maintenance, outbound SMTP access and a reputable sending IP. Confirm the host permits SMTP, use STARTTLS on 587 or implicit TLS on 465, and configure SPF, DKIM and DMARC for each sending domain. Check bounces and spam placement at the provider. An accepted SMTP handoff cannot prove inbox placement. There is no paid queue dependency.

## API conventions

Prefix the paths below with `/api/v1`. Send JSON requests over HTTPS. Use a signed-in driver session for driver settings and an owner session for administration. The ARC endpoints take a scoped bearer credential. Public confirmation and preference links contain private tokens. Keep those URLs out of analytics, access logs and support screenshots.

### Subscription and driver preferences

| Method and path | Request and behavior |
| --- | --- |
| `POST /public/email/subscribe` | Send `{"email":"tester@example.org","explicit_consent":true,"subscribed_pit_shop":false,"subscribed_community_events":true}`. Select at least one category. HTTP 201 indicates the verification flow. Existing linked subscriptions keep their current preferences. An unavailable relay returns 503. |
| `POST /public/email/verify` | The page at `/email/verify?token=…` submits `{"token":"…"}`. The single-use link expires in 24 hours. Success includes the preference token. Expired or used links return 404. |
| `GET` or `PATCH /public/email/preferences/{unsubscribe_token}` | Read the current categories or send both boolean fields `subscribed_pit_shop` and `subscribed_community_events`. The preference page is `/email/unsubscribe?token=…`. |
| `POST /public/email/unsubscribe/{unsubscribe_token}` | Withdraw consent for both lists. |
| `GET /driver/delivery` | Returns `email`, `community`, `pit_shop`, `discord` and `verified`. The last field represents current ASRT membership. |
| `POST /driver/delivery/challenge` | Send `{"email":"tester@example.org"}`. The active community sender sends an eight-digit code. It expires after ten minutes and permits five attempts. Request a replacement after one minute. |
| `PUT /driver/delivery` | Send `{"code":"12345678","community":true,"pit_shop":false}`. Omit the code after linking. The code is bound to the signed-in driver and only its keyed digest is stored. Address verification leaves Steam login unchanged. |
| `DELETE /driver/delivery` | Disconnect the address, unsubscribe both categories and invalidate prior management links. |
| `PATCH /social/discord-preferences` | Verified members can send `{"discord_notify_enabled":true}` to opt into Discord direct messages. |

Public signup may include development-only confirmation details in tests or when local authentication helpers are explicitly enabled outside production. Keep local helpers disabled in staging and production. Subscription consent, verification time, category choices and withdrawal time are recorded. Driver preference changes are audited. Email verification and requested driver codes are direct service messages. Marketing requires its own Pit Shop opt-in.

### Owner announcements

`POST /admin/notifications` creates a job after confirmation. Generate a new UUID per owner action and reuse it for retries of the same submission.

```json
{
  "idempotency_key": "63b87509-6aca-474f-974d-6c87d284243f",
  "approved": true,
  "title": "Qualifying time confirmed",
  "message": "See the race page for the revised qualifying time.",
  "audience": "event",
  "event_id": "5264b0e5-b66b-477f-ba58-72551cd1b9ca",
  "channels": ["portal", "email", "discord"]
}
```

Title length is 2–160 characters and message length is 2–1500. Choose each channel once. A successful result looks like `{"id":"…","duplicate":false,"recipients":12}`. The number counts matched recipients, including those who opted out of particular channels. Repeating an identical request returns the same job ID with `duplicate:true`. Reusing a key with changed content or selecting an empty audience returns 409. Invalid field combinations return 422.

| Audience | Selection |
| --- | --- |
| `members`, `sim_shepherd` | Current verified members, optionally restricted to the approved Sim Shepherds team |
| `acc`, `lmu`, `iracing`, `ac`, `no_hesi` | Verified members matching current simulator directory eligibility |
| `group` | Include up to 100 UUIDs in `driver_ids`. Use `GET /admin/notifications/members?q=ra` to find verified members by racing name. Other divisions can be selected manually. |
| `event` | Provide `event_id` for seated entrants of a published race. Use this audience for owner-approved results announcements. |
| `channel` | Specify only `["discord"]` and a 15–22 digit string `channel_id`. Use for public information only. |

Registration, waitlist placement, confirmation, relevant changes and cancellation create race notices in the race transaction. Portal delivery writes the notification immediately. The worker sends reminders for seated entrants within one hour of the start. Manual and automatic reminders share a guard per driver, event and scheduled start. Rescheduling permits a new reminder and suppresses pending reminders for the old time. Race-related email requires community consent. Discord DMs additionally require current verified membership and opt-in.

### Owner email API

- `GET /admin/email/senders` lists the two identities. `PUT /admin/email/senders/{sender_key}` saves the sender. Supply `display_name`, `from_email`, `reply_to_email`, `provider_type` (`smtp` or `self_hosted_relay`), `smtp_host`, `smtp_port`, `smtp_username`, `use_tls` and `is_active`. Supply `smtp_password` on creation or rotation, or `clear_password:true` to clear it. `POST /admin/email/senders/{sender_key}/test` accepts `{"to_email":"tester@example.org"}`.
- `GET /admin/email/subscribers` returns up to 200 recent subscribers and totals for the whole list.
- `GET /admin/email/campaigns` lists campaigns. `POST /admin/email/campaigns` creates a draft. Use `community_verified` with `community_events` and `pit_shop_verified` with `pit_shop`. The legacy `all_verified` filter still enforces the sender's consent category. Routine shop synchronization does not send campaigns. Hidden Pit Shop promotions are suppressed at handoff.
- Example draft for manual approval and dispatch follows. Add a future ISO 8601 `scheduled_for` with a UTC offset to schedule one dispatch. Cadence labels do not automatically create another campaign.

```json
{
  "sender_key": "community_events",
  "audience_filter": "community_verified",
  "subject": "Season calendar",
  "body_text": "The season calendar is ready on the ASRT race page."
}
```

Review `GET /admin/email/campaigns/{id}` for the plain text and optional HTML source. Append `/approve`, `/send` or `/cancel` to that path and use POST. Approval schedules a dated campaign or enables manual sending of an undated campaign. Cancellation is available until queueing. Dispatch returns `sending` and the worker handles individual recipients. `GET /admin/email/campaigns/{id}/logs` shows recent handoffs. Final campaign states are `sent`, `partial` and `failed`. The campaign's `failed_count` includes suppressed messages. Notification history separates these outcomes.

## ARC delivery protocol

See [ARC API v1](ARC_API_V1.md) for other bot operations. Configure `DISCORD_GUILD_ID` on both sides. An owner can issue a separate delivery credential in Notifications or via `POST /integrations/admin/service-tokens` with `{"name":"ARC delivery","service_type":"arc_bot","scopes":["notifications:deliver"]}`. Store the one-time `raw_token` in the bot's server-side secret store and use `Authorization: Bearer <raw_token>`. Revoke by token ID with owner-only `DELETE /integrations/admin/service-tokens/{id}`. This scope permits only delivery operations. It does not grant owner permissions.

1. Call `POST /integrations/arc/notifications/claim` with an empty body. A response of `{"delivery":null}` means wait before polling again. A claim returns one leased message. Example values are fictional.

```json
{
  "delivery": {
    "id": "a2823a55-6a6d-474a-8204-c6df73871c93",
    "lease": "edbf54ef-a190-49e2-98c7-9a36ab0ad643",
    "lease_expires_at": "2026-12-20T10:03:00Z",
    "guild_id": "900000000000000001",
    "destination": "dm",
    "destination_id": "600000000000000001",
    "title": "Race reminder",
    "message": "Qualifying starts at 11:00 UTC.",
    "event_id": "5264b0e5-b66b-477f-ba58-72551cd1b9ca"
  }
}
```

2. Check the official guild, current membership for a DM, channel ownership and the destination type (`dm` or `channel`). Treat all IDs as strings. Disable automatic mentions with `allowed_mentions.parse=[]`. Never redirect a failed private message to a public channel. Persist the delivery ID and successful Discord message ID so a repeated claim after restart can be acknowledged without resending.
3. Before lease expiry call `POST /integrations/arc/notifications/{delivery_id}/ack`. Successful delivery requires the actual Discord message ID as a 15–22 digit string.

```json
{"lease":"edbf54ef-a190-49e2-98c7-9a36ab0ad643","outcome":"delivered","message_id":"700000000000000001"}
```

The response includes `id` and `status`. For other outcomes omit `message_id`. Send `retrying` for temporary errors, `failed` for permanent rejections or `blocked` for privacy restrictions. The latter produces `suppressed`. HTTP 401 or 403 requires checking the token and scope. HTTP 409 indicates a stale or completed lease. Discard the stale receipt and wait for a fresh claim. Fix malformed requests on 422. Honor `Retry-After` on 429 and back off with jitter for timeouts or 5xx responses. Lost acknowledgements are possible, so preserve the Discord receipt across retries.

## Recovery and checks

`GET /admin/notifications?offset=0` gives totals, 25 jobs per page with channel/status/reason counts, worker reports, sender and guild readiness, ARC credential presence and the last successful claim time. An issued token alone does not establish bot connectivity.

- Each external delivery starts as `queued` or `suppressed`. Consent, relevant eligibility, race state and guild are checked again at claim time. Already claimed deliveries can finish after preferences change.
- `processing` has a 180-second lease. Abandoned work can be reclaimed after expiry. Transient errors enter `retrying` with 60, 120, 240 and 480 second delays. Five unsuccessful attempts lead to `failed`. The email worker handles up to 20 messages per pass. Unclaimed messages older than 48 hours are suppressed on the next claim attempt.
- Review failures with the provider before using `POST /admin/notifications/{job_id}/retry`. Only failed deliveries return to the queue, with fresh attempt counts. Suppressed and delivered items stay closed. A provider may accept a message moments before an outage prevents the receipt from being saved. Check for possible duplicates before manual retry.
- In `apps/api`, run `python -m pytest -q tests/test_delivery.py`. These tests use isolated SQLite databases, a relay double and local ARC requests. In `apps/web`, run `npm run typecheck`.
- For live verification use only owner-approved test recipients. Confirm the six worker reports, email verification, separate category opt-outs, one approved test campaign and its logs. Then register a tester, confirm portal and inbox delivery, test an ARC DM and confirm that revoking membership before the next claim suppresses it. Live SMTP acceptance, inbox placement, Discord permissions and service uptime need deployment-specific checks.
