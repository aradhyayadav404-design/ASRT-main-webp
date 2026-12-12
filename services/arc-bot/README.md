# ASRT ARC Discord Bot (Independent Companion Service)

This standalone service connects the official ASRT Discord server to the ASRT backend using official `discord.py` gateway events (`on_member_join`, `on_member_remove`, `on_member_update`) and a scoped `drivers:verify` service token from `/admin`.

- **Zero Mandatory Recurring Cost:** Runs locally or as a lightweight Docker/systemd process on the Oracle Always Free server.
- **Website Independence:** The ASRT public website and backend continue functioning normally even when this bot is stopped or offline.
- **Membership updates:** A delivered leave event revokes verified-member access. During a delivery outage, verification expires at the configured cutoff unless a trusted check refreshes it.

[Discord owner setup](../../docs/DISCORD_INTEGRATION_SETUP.md) · [ARC API v1 contract](../../docs/ARC_API_V1.md)
