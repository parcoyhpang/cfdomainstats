# CF Domain Stats

![CF Domain Stats showing traffic and a world map for a demo site](docs/screenshots/hero.png)

A native macOS app that keeps your Cloudflare analytics on your own Mac. It pulls HTTP, Web Analytics (RUM), Core Web Vitals, firewall, DNS and Workers stats into a local SQLite database, shows them in an AppKit window, and writes a JSON briefing that any AI assistant or script can read without ever seeing your API token.

- **Local first.** Data lives in `~/Library/Application Support/CFDomainStats/`. Nothing is sent anywhere except Cloudflare's own API.
- **Private by default.** Visitor IPs and full user agents are not stored unless you opt in.
- **Background sync.** An optional LaunchAgent refreshes stats on a schedule, even with the app closed.
- **Scriptable.** Every feature is available headless through `python -m cfstats`.

Sections: Overview, Traffic, Pages, Hosts, Audience, Referrers, Performance, Cache, Security, DNS, Workers, Compare, Insights and Library, filterable by zone, hostname, date range and path prefix.

## Screenshots

| Overview | Traffic heatmaps |
|---|---|
| ![Overview](docs/screenshots/overview.png) | ![Traffic](docs/screenshots/traffic.png) |
| **World map** | **Core Web Vitals** |
| ![Map](docs/screenshots/map.png) | ![Performance](docs/screenshots/performance.png) |
| **Security** | **AI insights** |
| ![Security](docs/screenshots/security.png) | ![Insights](docs/screenshots/insights.png) |

All screenshots use fictional demo data. Try it yourself without a token:

```bash
CFSTATS_HOME=/tmp/cfdemo CFSTATS_DEMO=1 .venv/bin/python -m cfstats demo --open
```

## Requirements

- macOS 14 or later
- Python 3.12 (`brew install python@3.12`)
- A Cloudflare API token (see below)

## Quick start

```bash
git clone https://github.com/parcoyhpang/cfdomainstats.git
cd cfdomainstats
./run.sh            # creates .venv, installs dependencies, opens the app
```

Open **Settings**, paste your token, click **Verify**, then **Refresh**.

## Cloudflare API token

Create a custom token at <https://dash.cloudflare.com/profile/api-tokens> with:

| Scope   | Permission                 | Needed for |
|---------|----------------------------|------------|
| Zone    | Zone: Read                 | listing zones |
| Zone    | Analytics: Read            | HTTP, firewall, DNS |
| Account | Account Analytics: Read    | Web Analytics, Web Vitals, Workers |
| Account | Account Settings: Read     | optional; account name only |

The token is stored in the macOS Keychain (service `CFDomainStats`) and never written to the database, briefing, or logs.

## Command line

```bash
.venv/bin/python -m cfstats verify          # check the token and list zones
.venv/bin/python -m cfstats sync            # refresh everything (exit 75 if a sync is already running)
.venv/bin/python -m cfstats briefing        # rewrite briefing.json from the local DB
.venv/bin/python -m cfstats paths           # print data file locations
.venv/bin/python -m cfstats install-agent   # schedule background sync
.venv/bin/python -m cfstats agent-status    # is the background job loaded?
.venv/bin/python -m cfstats uninstall-agent
```

Set `CFSTATS_HOME` to use a different data directory. `cfstats demo` fills it with synthetic data and refuses to touch the default directory.

## Building the app bundle

```bash
./build-dist.sh
open "dist/CF Domain Stats.app"
```

The repository does not ship an app icon. To brand your build, put a 1024x1024 PNG at `icons/AppIcon.png` or set `CFSTATS_ICON=/path/to/icon.png`. Set `CFSTATS_APP_ID` to use your own bundle identifier. The bundle links against your local Python 3.12, so it is meant for the Mac that built it.

## AI briefing

After each sync the app writes `briefing/briefing.json` and `briefing/SCHEMA.md`. Point any AI routine at those files and have it write `briefing/latest-analysis.json`; the Insights pane reloads automatically. See [docs/ai-routine.md](docs/ai-routine.md).

## Development

```bash
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
ruff check .
```

Regenerate screenshots with `./scripts/screenshots.sh`. See [CONTRIBUTING.md](CONTRIBUTING.md). Security issues: [SECURITY.md](SECURITY.md).

## Licence

MIT. See [LICENSE](LICENSE) and [NOTICE.md](NOTICE.md). Not affiliated with Cloudflare, Inc.
