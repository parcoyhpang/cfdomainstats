# Changelog

## 1.0.0 (2026-12-26)

First open-source release.

- Native AppKit app for Cloudflare HTTP, Web Analytics, Core Web Vitals, firewall, DNS and Workers analytics, stored locally in SQLite.
- Headless `cfstats` command line and an optional background LaunchAgent (idempotent install, cross-process sync lock).
- AI briefing files (`briefing/briefing.json`, `SCHEMA.md`) for any assistant or script, without exposing the API token.
- Token kept in the macOS Keychain through the Security framework.
- Visitor IPs and full user agents stored only with an explicit opt-in.
- Web Analytics breakdowns batched into aliased GraphQL requests to stay inside Cloudflare's rate limits.
- Works with tokens that cannot list accounts (falls back to each zone's account).
