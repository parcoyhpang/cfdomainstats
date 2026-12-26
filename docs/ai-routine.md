# Connecting an AI routine

CF Domain Stats keeps analytics on your Mac. An AI assistant (Grok, Claude, ChatGPT, a local model, or a plain script) can read the local files and write analysis back. Do not give the assistant your Cloudflare API token.

Print the current paths:

```bash
.venv/bin/python -m cfstats paths
```

Default locations under `~/Library/Application Support/CFDomainStats/`:

- `briefing/briefing.json`: summary of the selected zone, host and range
- `briefing/SCHEMA.md`: field and table reference
- `stats.sqlite`: full local database (open read-only)
- `briefing/latest-analysis.json`: where the routine writes its analysis

## Routine steps

1. Refresh if the briefing is stale: `python -m cfstats sync`
2. Read `SCHEMA.md`, then `briefing.json`
3. Optionally query SQLite read-only for drill-down
4. Write `latest-analysis.json` with `summary`, `findings`, `risks` and `actions`
5. The Insights pane reloads when that file changes

Install the LaunchAgent from Settings so the briefing stays current for scheduled analysis.
