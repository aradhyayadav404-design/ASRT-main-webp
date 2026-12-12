# ASRT ARC API v1

ARC runs separately from the website. It uses the ASRT backend to relay observations from the official Discord server and read upcoming races. This contract describes the endpoints available in the current checkout.

## Connect ARC

1. Configure the same official `DISCORD_GUILD_ID` in ASRT and ARC. Run ARC with the installed bot's `DISCORD_BOT_TOKEN` and Server Members Intent. [Discord setup](DISCORD_INTEGRATION_SETUP.md)
2. In Owner Studio, open **Staff, ARC & Health → Generate Scoped ARC Token**. This creates an ARC credential with `drivers:verify` and `events:read`. For API provisioning, an authenticated owner can send `POST /api/v1/integrations/admin/service-tokens` with the body below. The HTTP 201 response includes `raw_token` once and a `token_prefix` for identification.
3. Store the raw value as `ASRT_ARC_SERVICE_TOKEN` in ARC's private runtime configuration. Use an approved secret store or provision it directly on the host. Keep logs to status codes and token prefixes.
4. Set `ASRT_API_BASE_URL` to `http://127.0.0.1:8000/api/v1` for the native local preview. Use the backend's HTTPS URL with the same `/api/v1` suffix in production. The route paths below are relative to that base.

```json
{
  "name": "ASRT ARC",
  "service_type": "arc_bot",
  "scopes": ["events:read", "drivers:verify"]
}
```

Send `Authorization: Bearer <ASRT_ARC_SERVICE_TOKEN>` on each ARC request and `Content-Type: application/json` for POST bodies.

| Method | Path | Scope | Purpose |
| --- | --- | --- | --- |
| GET | `/integrations/arc/ping` | `events:read` | Check backend connectivity and the credential's read scope |
| GET | `/integrations/arc/events` | `events:read` | Read up to 20 active or upcoming races |
| POST | `/integrations/arc/discord-event` | `drivers:verify` | Report a membership event from the official guild |
| POST | `/integrations/arc/discord-membership` | `drivers:verify` | Reconcile an already-linked driver from a current guild membership check |

## Membership events

`POST /integrations/arc/discord-event` is the companion bot's normal write route. Send this after a trusted Discord gateway event from the official guild. IDs are JSON strings. The sample IDs are fictional.

```json
{
  "event_type": "member_join",
  "guild_id": "900000000000000001",
  "discord_user_id": "600000000000000001",
  "discord_username": "example_racer",
  "role_ids": []
}
```

`event_type` accepts `member_join`, `member_rejoin`, `member_leave`, and `member_role_update`. The bundled companion reports rejoining through `member_join`. `guild_id` and `discord_user_id` are required strings of 10–64 characters. `discord_username` and `role_ids` are optional. A supplied nonempty username updates the linked profile. `role_ids` is accepted for compatibility. Website membership is determined from `event_type`. The backend checks the guild ID when `DISCORD_GUILD_ID` is configured, so set it on both services before live use.

For a driver already linked by Discord user ID, a join, rejoin, or role update sets verification to true and records the server's current time. HTTP 200 returns:

```json
{
  "processed": true,
  "matched_driver": true,
  "driver_id": "d670fba3-5376-49b0-9b1e-71a1a214bf9a",
  "event_type": "member_join",
  "discord_server_member_verified": true,
  "verified_at": "2026-12-11T09:00:00+00:00"
}
```

A leave clears verification and returns `discord_server_member_verified: false` and `verified_at: null`. For an unlinked Discord identity the request still returns HTTP 200 with `{"processed":true,"matched_driver":false,"event_type":"member_join"}`. The driver must link Discord through the portal before a later event or membership check can update the profile.

For a point-in-time check, send `POST /integrations/arc/discord-membership` after verifying the linked user's current membership in the official guild. This route trusts the scoped service's supplied observation.

```json
{"discord_user_id": "600000000000000001", "is_server_member": true}
```

HTTP 200 returns:

```json
{
  "driver_id": "d670fba3-5376-49b0-9b1e-71a1a214bf9a",
  "discord_user_id": "600000000000000001",
  "discord_server_member_verified": true
}
```

An unlinked ID returns HTTP 404. A true observation refreshes the verification timestamp and a false observation clears it. Member access also requires a verified Steam identity. Discord verification expires at the configured `DISCORD_MEMBERSHIP_VERIFICATION_TTL_HOURS` cutoff, which defaults to 168 hours. The driver can still reach their personal portal after membership is revoked or expires.

## Read endpoints

`GET /integrations/arc/ping` returns HTTP 200 with the authenticated service details. Use it to verify the API connection and read scope.

```json
{"status":"authenticated","service_name":"ASRT ARC","service_type":"arc_bot","website_independent":true}
```

`GET /integrations/arc/events` returns HTTP 200. It includes upcoming, registration-open, and live races sorted by start time, with effective status for scheduled races. `starts_at` can be an ISO 8601 UTC timestamp or `null`. An empty feed returns `{"count":0,"events":[]}`.

```json
{
  "count": 1,
  "events": [
    {
      "id": "5264b0e5-b66b-477f-ba58-72551cd1b9ca",
      "slug": "example-endurance-race",
      "title": "Example Endurance Race",
      "simulator": "acc",
      "status": "registration_open",
      "starts_at": "2026-12-20T16:00:00+00:00"
    }
  ]
}
```

Use `GET /health` for database readiness. It returns HTTP 200 when healthy and HTTP 503 when the database check fails.

## Errors and delivery

| Status | Meaning and handling |
| --- | --- |
| 401 | Missing, invalid, inactive, or expired token. Confirm the provisioned credential with the owner. |
| 403 | Missing scope or a mismatched configured guild ID. Check the scope and official guild configuration. |
| 404 | The membership check did not match a linked driver. Wait for the driver to link Discord. |
| 422 | Invalid request shape or event type. Use the current schema. |
| 429 | Rate limited. Respect the `Retry-After` response header. |
| 5xx or timeout | Availability or delivery is uncertain. Reconcile membership from a fresh official-guild observation once service returns. |

The API returns error details in `detail`. The bundled companion attempts one request per gateway event and logs the outcome. Event writes apply in arrival order, and repeating a positive event refreshes the timestamp again. Persistent delivery, event deduplication and ordering guarantees, and outbound notification delivery are future work. The events endpoint provides race data for ARC to consume.

The repository tests exercise service-token access, guild matching, membership updates, and removal of gated access locally. Live verification still requires the configured official Discord application, bot, guild, and a linked test driver. [Integration tests](../apps/api/tests/test_discord_bot_and_master_integration.py) · [Access tests](../apps/api/tests/test_social_and_chat.py)
