"""AI-readable briefing JSON and schema notes."""

from __future__ import annotations

import json
from typing import Any

from . import db
from .formatters import (
    cwv_rating,
    format_bytes,
    format_delta,
    format_int,
    iso_utc,
    range_bounds,
    utc_now,
)
from .store import ANALYSIS_PATH, BRIEFING_PATH, SCHEMA_PATH, briefing_paths, ensure_dirs

SCHEMA_TEXT = """# CF Domain Stats schema

This folder is the contract for an AI routine. Read these files only. Do not call the Cloudflare API and do not read Keychain.

## Files

- `briefing.json` — compact snapshot for routine analysis
- `latest-analysis.json` — write your findings here
- `../stats.sqlite` — full history, open read-only
- `SCHEMA.md` — this document

## SQLite tables

- `zones` — Cloudflare zones on the account
- `hosts` — discovered hostnames / subdomains
- `http_timeseries` — HTTP requests, bytes, visits, cache, 4xx/5xx. `hostname=''` is zone-wide. `sampled=1` means Adaptive sampling
- `http_breakdowns` — top paths, countries, cache, status, devices, hosts, ASNs, methods, colos, protocols for `24h` / `7d` / `30d`
- `rum_timeseries` / `rum_pages` / `rum_breakdowns` — Web Analytics pageviews, visits, referrers, audience
- `web_vitals` — Core Web Vitals. Timing fields are microseconds. CLS is unitless. Negative means unavailable
- `firewall_events` / `firewall_breakdowns` — WAF / firewall activity. Client IPs are empty unless Settings enabled them
- `dns_timeseries` / `dns_breakdowns` — DNS queries
- `workers` — Worker invocations when the account has Worker analytics
- `anomalies` — locally detected spikes, drops, error jumps, CWV issues
- `sync_runs` — sync history, GraphQL budget, notes
- `analyses` — optional history of analysis payloads

Times in SQLite are UTC. The Mac UI shows Hong Kong time.

## Example SQL

```sql
SELECT bucket, requests, bytes FROM http_timeseries
WHERE hostname='' AND granularity='day'
ORDER BY bucket DESC LIMIT 14;

SELECT path, pageviews, visits FROM rum_pages
WHERE range_key='7d' AND hostname=''
ORDER BY pageviews DESC LIMIT 20;
```

## Analysis file shape

Write `latest-analysis.json` as:

```json
{
  "generated_at": "ISO-8601 UTC",
  "summary": "2-4 sentence overview",
  "findings": [{"title": "...", "detail": "...", "severity": "low|medium|high"}],
  "risks": ["..."],
  "actions": ["..."]
}
```
"""


def write_schema() -> None:
    ensure_dirs()
    SCHEMA_PATH.write_text(SCHEMA_TEXT.strip() + "\n", encoding="utf-8")


def _top(rows: list[dict[str, Any]], key: str, value: str, limit: int = 8) -> list[dict[str, Any]]:
    items = []
    for row in rows[:limit]:
        items.append({"name": row.get(key) or "(none)", "value": row.get(value) or 0})
    return items


def build_briefing(settings: dict[str, Any]) -> dict[str, Any]:
    db.init_db()
    zone_id = settings.get("selected_zone_id") or ""
    zones = db.list_zones()
    zone = next((item for item in zones if item["id"] == zone_id), zones[0] if zones else None)
    if zone and not zone_id:
        zone_id = zone["id"]
    hostname = settings.get("selected_host") or ""
    range_key = settings.get("range_key") or "7d"
    start, end = range_bounds(range_key, settings.get("custom_start") or "", settings.get("custom_end") or "")
    prev_start, prev_end = db.previous_window(start, end)
    http = db.sum_http(zone_id, hostname, start, end) if zone_id else {}
    http_prev = db.sum_http(zone_id, hostname, prev_start, prev_end) if zone_id else {}
    rum = db.sum_rum(zone_id, hostname, start, end) if zone_id else {}
    rum_prev = db.sum_rum(zone_id, hostname, prev_start, prev_end) if zone_id else {}
    vitals = db.web_vitals_rows(zone_id, hostname, range_key if range_key in ("24h", "7d", "30d") else "7d") if zone_id else []
    site_vitals = vitals[0] if vitals else {}
    cache_rows = db.breakdowns("http_breakdowns", zone_id, hostname, "7d", "cache") if zone_id else []
    cache_total = sum(float(row.get("requests") or 0) for row in cache_rows) or 1
    cache_hits = sum(float(row.get("requests") or 0) for row in cache_rows if str(row.get("key") or "").lower() == "hit")
    rum_countries = db.breakdowns("rum_breakdowns", zone_id, hostname, "7d", "country") if zone_id else []
    http_countries = db.breakdowns("http_breakdowns", zone_id, hostname, "7d", "country") if zone_id else []
    sync = db.latest_sync() or {}
    paths = briefing_paths()
    briefing = {
        "generated_at": iso_utc(utc_now()),
        "app": "CF Domain Stats",
        "read_first": [
            paths["schema"],
            paths["briefing"],
            paths["sqlite"],
        ],
        "write_analysis_to": paths["analysis"],
        "timezone_display": settings.get("timezone") or "local",
        "sampling_note": "Adaptive Cloudflare datasets are sampled estimates. Daily HTTP rollups are exact when present.",
        "privacy_note": "Client IP addresses are omitted unless Settings enabled IP drill-down.",
        "selection": {
            "zone_id": zone_id,
            "zone_name": zone["name"] if zone else "",
            "hostname": hostname or "(all hosts)",
            "range_key": range_key,
            "start": iso_utc(start),
            "end": iso_utc(end),
            "path_prefix": settings.get("path_prefix") or "",
        },
        "zones": [{"id": item["id"], "name": item["name"], "plan": item.get("plan")} for item in zones],
        "hosts": db.list_hosts(zone_id) if zone_id else [],
        "kpis": {
            "requests": http.get("requests", 0),
            "requests_delta": format_delta(http.get("requests", 0), http_prev.get("requests", 0)),
            "bytes": http.get("bytes", 0),
            "bytes_human": format_bytes(http.get("bytes", 0)),
            "visits": rum.get("visits", 0) or http.get("visits", 0),
            "pageviews": rum.get("pageviews", 0),
            "pageviews_delta": format_delta(rum.get("pageviews", 0), rum_prev.get("pageviews", 0)),
            "cache_hit_ratio": cache_hits / cache_total,
            "status_5xx": http.get("status_5xx", 0),
        },
        "top_pages": _top(db.rum_pages(zone_id, hostname, "7d", settings.get("path_prefix") or ""), "path", "pageviews")
        if zone_id
        else [],
        "top_http_paths": _top(
            db.breakdowns("http_breakdowns", zone_id, hostname, "7d", "path", settings.get("path_prefix") or ""),
            "key",
            "requests",
        )
        if zone_id
        else [],
        "top_referrers": _top(db.breakdowns("rum_breakdowns", zone_id, hostname, "7d", "referrer"), "key", "pageviews")
        if zone_id
        else [],
        "top_countries": _top(rum_countries, "key", "pageviews") if rum_countries else _top(http_countries, "key", "requests"),
        "firewall_actions": _top(db.firewall_rows(zone_id, hostname, "7d", "action"), "key", "events") if zone_id else [],
        "web_vitals": {
            "lcp_p75_us": site_vitals.get("lcp_p75"),
            "inp_p75_us": site_vitals.get("inp_p75"),
            "cls_p75": site_vitals.get("cls_p75"),
            "ttfb_p75_us": site_vitals.get("ttfb_p75"),
            "lcp_rating": cwv_rating("lcp", site_vitals.get("lcp_p75")),
            "inp_rating": cwv_rating("inp", site_vitals.get("inp_p75")),
            "cls_rating": cwv_rating("cls", site_vitals.get("cls_p75")),
        },
        "anomalies": db.anomaly_rows(),
        "sync": {
            "status": sync.get("status"),
            "finished_at": sync.get("finished_at"),
            "notes": sync.get("notes"),
            "graphql_budget": sync.get("graphql_budget"),
        },
        "glossary": {
            "requests": "HTTP requests seen at the Cloudflare edge",
            "pageviews": "RUM page loads from the Web Analytics beacon",
            "visits": "RUM visits",
            "P75": "75th percentile, used for Core Web Vitals ratings",
        },
        "human_kpis": {
            "requests": format_int(http.get("requests", 0)),
            "pageviews": format_int(rum.get("pageviews", 0)),
            "bytes": format_bytes(http.get("bytes", 0)),
        },
    }
    return briefing


def write_briefing(settings: dict[str, Any]) -> dict[str, Any]:
    write_schema()
    briefing = build_briefing(settings)
    BRIEFING_PATH.write_text(json.dumps(briefing, indent=2) + "\n", encoding="utf-8")
    return briefing


def load_analysis() -> dict[str, Any] | None:
    if not ANALYSIS_PATH.exists():
        return None
    try:
        payload = json.loads(ANALYSIS_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(payload, dict):
        db.save_analysis(payload)
        return payload
    return None
