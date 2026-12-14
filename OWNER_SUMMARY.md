# ASRT site status

**14 December 2026**

The test site is up. The newest changes were checked locally and are awaiting staging review. [Test site](https://asrt-dev.netlify.app/) · [Full feature report](FEATURE_REPORT.md)

**What was there before.** The ASRT design, public pages, Steam sign-in, driver area, friends and chat, racing, news, Pit Shop and owner dashboard were already in place. Our first recorded project change was on 11 December.

**What we added or improved.** Visitors can browse without popups. Steam-only drivers keep their personal area. Friends and chat require current ASRT Discord verification, and drivers can see when it expires. The owner has more control over race timing, eligibility, rosters and waitlists. The latest local work adds more draft previews, notifications, email preferences and shop controls.

**What works in tests.** All 81 local checks passed, including registration, waitlists and loss of chat access after verification expires or is revoked. We checked page layouts at three screen widths, signed into Owner Studio, opened all 14 sections and published a change from a private draft.

**What still needs attention.** Staging’s race list timed out once, then showed no events. Draft images can be viewed by anyone with the link. A delayed Discord update could restore access after a driver leaves. The 1,500-user target remains unverified.

**What’s next.** Use one test driver and one race to check Steam, Discord, registration and real notifications. Verify approved shop prices and stock, test on a real phone, and repeat the backup and traffic checks. Share provider credentials through hosting secret settings or a private password vault.

This audit changed no app code and made no changes to staging.
