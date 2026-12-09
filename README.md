# Elle Cleaner V2 beta

Multi-user, multi-channel Telegram moderation tool. Preview-only by default. Public beta: validate live Telegram access and report issues; coverage varies by channel.

## Commands
- Add bot as channel admin with ban permission; send /add @channel privately. Numeric channel IDs require a resolvable cached entity.
- /channels, /use -100…, /remove -100…, /status manage your own channels.
- /scan opens a range menu (100, 250, 500, 1000); /scan 501-1000 selects custom positions. 1-based, max 1000 per request, max end 10000. Telegram may expose only part of membership and order may change; this is not a stable snapshot. Requests obey rate limits.
- /review and /cancel manage the current approval. Approval is bound to the requesting user and selected channel, single-use, expires after two hours. Only Telegram Deleted/Fake/Scam flags qualify, with current rights and flags rechecked before each ban. Max 25 per approval.
- /admin shows aggregate stats to the platform owner. /block ID and /unblock ID manage access to the bot, not membership of Telegram channels.

## Deployment
Keep PUBLIC_BETA=0 and ALLOW_BANS=0 for owner-only preview testing. Enable registration and bans separately only after end-to-end testing and explicit release approval. Use one replica and a private persistent /data volume for SQLite and the Telegram bot session. Do not run the same bot token in parallel with V1. Never commit secrets, databases or sessions. The old V1 registrations and scheduled scan are not migrated automatically. The owner must register a channel again in V2. Daily scan is opt-in with /daily on or /daily off; first 100 accessible members of the selected channel at 09:00 Yemen time, no automatic bans. /language selects Arabic or English for menus and scan reports; some diagnostics remain bilingual.

Run python -m unittest discover -v and python -m py_compile main.py range_rules.py. These tests do not exercise real Telegram permission or participant APIs. Verify live scan coverage, private channel onboarding, persistence and permissions with a test channel before release. Review hosting costs.

## V2.1 onboarding
The official channel @elle_msz8 is required for member-facing features; the operator is exempt for recovery. Add the bot as an administrator in that channel. Membership is checked before protected commands, callbacks and scheduled scans; failures deny access without banning anyone. Help, language, guide, cancellation, unlinking and disabling scheduled scans remain available. First verified start prompts for language and shows the guide. Owner can attach up to four official post links with `/setguide https://t.me/elle_msz8/123 ...`; use `/setguide off` to clear. These posts are forwarded when possible; a text guide and official channel link are always available. No automatic bans.
