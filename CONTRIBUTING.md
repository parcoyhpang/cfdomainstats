# Contributing

Thanks for helping. Bug reports, fixes and new Cloudflare datasets are all welcome.

## Setup

```bash
python3.12 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/python -m pytest
ruff check .
```

Tests never call Cloudflare and use a temporary data directory (`CFSTATS_HOME`). Please keep it that way: add fixtures instead of live calls.

## Layout

- `cfstats/cloudflare.py`: REST and GraphQL client
- `cfstats/sync.py`: dataset pulls into SQLite
- `cfstats/db.py`: schema and queries
- `cfstats/briefing.py`: AI briefing JSON and schema notes
- `cfstats/window.py`, `settings_sheet.py`, `charts.py`, `maps.py`: AppKit UI (PyObjC)
- `cfstats/launchagent.py`: background sync scheduling

## Guidelines

- Never log or persist the API token. Keychain access goes through `cfstats/keychain.py` only.
- New personal data (IPs, user agents, anything identifying visitors) must sit behind the privacy opt-in.
- PyObjC classes: helper methods that take arguments but are not Objective-C selectors need `@objc.python_method`.
- Keep pull requests focused, with a test for every bug fix.
