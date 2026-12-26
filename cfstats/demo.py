"""Synthetic demo data for screenshots, development and trying the app without a token.

Usage: ``CFSTATS_HOME=/tmp/cfdemo python -m cfstats demo``
Everything is generated from a fixed seed, so screenshots are reproducible.
Refuses to write into the default data directory, so real stats are never touched.
"""

from __future__ import annotations

import math
import random
from datetime import timedelta
from typing import Any

from . import db, store
from .briefing import write_briefing, write_schema
from .formatters import iso_utc, utc_now

ZONE_ID = "d3m0000000000000000000000000c0ff"
ACCOUNT_ID = "d3m0000000000000000000000000acct"
ZONE = "brightbean.coffee"
HOSTS = {
    ZONE: 0.46,
    f"www.{ZONE}": 0.12,
    f"shop.{ZONE}": 0.24,
    f"blog.{ZONE}": 0.11,
    f"api.{ZONE}": 0.07,
}
PAGES = [
    ("/", 0.22), ("/menu", 0.12), ("/shop", 0.10), ("/shop/espresso-blend", 0.07),
    ("/shop/single-origin-ethiopia", 0.05), ("/blog/how-to-dial-in-espresso", 0.06),
    ("/blog/cold-brew-at-home", 0.04), ("/locations", 0.06), ("/about", 0.04),
    ("/subscribe", 0.04), ("/cart", 0.05), ("/checkout", 0.03), ("/contact", 0.02),
    ("/blog/latte-art-basics", 0.03), ("/gift-cards", 0.02), ("/careers", 0.01),
]
COUNTRIES = [
    ("US", 0.31), ("GB", 0.12), ("HK", 0.09), ("DE", 0.07), ("JP", 0.06), ("CA", 0.06),
    ("AU", 0.05), ("SG", 0.04), ("FR", 0.04), ("NL", 0.03), ("TW", 0.03), ("KR", 0.02),
    ("IN", 0.02), ("BR", 0.02), ("SE", 0.01), ("NZ", 0.01), ("IE", 0.01), ("ES", 0.01),
]
COUNTRY_NAMES = {
    "US": "United States", "GB": "United Kingdom", "HK": "Hong Kong", "DE": "Germany", "JP": "Japan",
    "CA": "Canada", "AU": "Australia", "SG": "Singapore", "FR": "France", "NL": "Netherlands",
    "TW": "Taiwan", "KR": "South Korea", "IN": "India", "BR": "Brazil", "SE": "Sweden",
    "NZ": "New Zealand", "IE": "Ireland", "ES": "Spain", "RU": "Russia", "CN": "China", "VN": "Vietnam",
}
RANGES = {"24h": 1, "7d": 7, "30d": 30}


def _split(total: float, weights: list[tuple[str, float]], rng: random.Random, jitter: float = 0.15) -> list[tuple[str, float]]:
    raw = [(key, w * (1 + rng.uniform(-jitter, jitter))) for key, w in weights]
    scale = sum(w for _, w in raw)
    return [(key, round(total * w / scale)) for key, w in raw]


def _daily_shape(hour: int) -> float:
    # Coffee-shop traffic: morning peak, lunch bump, quiet nights (UTC-ish blend of regions).
    return 0.35 + 0.9 * math.exp(-((hour - 8) ** 2) / 10) + 0.55 * math.exp(-((hour - 13) ** 2) / 6) + 0.3 * math.exp(-((hour - 20) ** 2) / 8)


def generate(force: bool = False) -> dict[str, Any]:
    default_home = store.Path.home() / "Library" / "Application Support" / "CFDomainStats"
    if store.APP_SUPPORT == default_home and not force:
        raise SystemExit("Refusing to overwrite real data. Set CFSTATS_HOME=/some/tmp/dir first.")
    rng = random.Random(42)
    if store.DB_PATH.exists():
        store.DB_PATH.unlink()
    db.init_db()
    now = utc_now().replace(minute=0, second=0, microsecond=0)

    db.replace_zones([{"id": ZONE_ID, "name": ZONE, "account_id": ACCOUNT_ID, "account_name": "Bright Bean Coffee", "plan": "Pro", "status": "active"}])
    db.upsert_hosts([(ZONE_ID, host, src) for host in HOSTS for src in ("http", "rum")])

    # Hourly HTTP series for 31 days, all hosts and per host, with a launch spike 9 days ago.
    hourly: list[dict[str, Any]] = []
    daily_totals: dict[str, dict[str, float]] = {}
    for h in range(31 * 24, 0, -1):
        t = now - timedelta(hours=h)
        days_ago = h / 24
        growth = 1 + (31 - days_ago) * 0.012
        weekend = 0.82 if t.weekday() >= 5 else 1.0
        spike = 1 + 0.75 * math.exp(-((days_ago - 3) ** 2) / 0.08)
        base = 1900 * _daily_shape(t.hour) * growth * weekend * spike * rng.uniform(0.88, 1.12)
        for host, share in [("", 1.0), *HOSTS.items()]:
            req = base * share
            row = {
                "zone_id": ZONE_ID, "hostname": host, "bucket": iso_utc(t), "granularity": "hour",
                "requests": round(req), "bytes": round(req * rng.uniform(38_000, 52_000)),
                "visits": round(req * 0.11), "uniques": 0.0, "cached_requests": round(req * 0.58),
                "status_4xx": round(req * rng.uniform(0.018, 0.03)), "status_5xx": round(req * rng.uniform(0.0005, 0.002)),
                "sampled": 1,
            }
            hourly.append(row)
            day = iso_utc(t.replace(hour=0))
            agg = daily_totals.setdefault(f"{host}|{day}", {k: 0.0 for k in ("requests", "bytes", "visits", "cached_requests", "status_4xx", "status_5xx")})
            for k in agg:
                agg[k] += row[k]
    for key, agg in daily_totals.items():
        host, day = key.split("|")
        hourly.append({"zone_id": ZONE_ID, "hostname": host, "bucket": day, "granularity": "day",
                       "uniques": round(agg["visits"] * 0.7), "sampled": 0, **{k: round(v) for k, v in agg.items()}})
    db.upsert_http_timeseries(hourly)

    def window_total(days: int, host: str = "") -> float:
        cutoff = iso_utc(now - timedelta(days=days))
        return sum(r["requests"] for r in hourly if r["granularity"] == "hour" and r["hostname"] == host and r["bucket"] >= cutoff)

    # HTTP breakdowns.
    http_rows = []
    for range_key, days in RANGES.items():
        start, end = iso_utc(now - timedelta(days=days)), iso_utc(now)
        for host in ["", *HOSTS]:
            total = window_total(days, host)
            dims = {
                "country": COUNTRIES,
                "path": PAGES + [("/wp-login.php", 0.004), ("/.env", 0.002), ("/xmlrpc.php", 0.002), ("/favicon.ico", 0.05), ("/static/app.js", 0.08)],
                "status": [("200", 0.84), ("304", 0.07), ("301", 0.03), ("404", 0.035), ("403", 0.012), ("429", 0.003), ("500", 0.0012), ("522", 0.0004)],
                "cache": [("hit", 0.52), ("dynamic", 0.24), ("miss", 0.09), ("revalidated", 0.06), ("expired", 0.04), ("bypass", 0.03), ("none", 0.02)],
                "device": [("desktop", 0.54), ("mobile", 0.41), ("tablet", 0.05)],
                "protocol": [("HTTP/2", 0.58), ("HTTP/3", 0.34), ("HTTP/1.1", 0.075), ("HTTP/1.0", 0.005)],
                "method": [("GET", 0.93), ("POST", 0.05), ("HEAD", 0.015), ("OPTIONS", 0.005)],
                "colo": [("LHR", 0.14), ("HKG", 0.1), ("SJC", 0.1), ("IAD", 0.12), ("FRA", 0.08), ("NRT", 0.07), ("SIN", 0.05), ("SYD", 0.05), ("YYZ", 0.06), ("AMS", 0.04), ("ORD", 0.08), ("LAX", 0.07)],
                "asn": [("7922", 0.12), ("701", 0.08), ("2856", 0.07), ("4760", 0.06), ("3320", 0.05), ("16509", 0.03), ("14061", 0.01)],
            }
            if not host:
                dims["host"] = list(HOSTS.items())
            for dim, weights in dims.items():
                for key, value in _split(total, weights, rng):
                    if value > 0:
                        http_rows.append({"zone_id": ZONE_ID, "hostname": host, "range_key": range_key, "range_start": start, "range_end": end,
                                          "dimension": dim, "key": key, "requests": value, "bytes": round(value * rng.uniform(30_000, 60_000))})
    db.replace_rows("http_breakdowns", "zone_id=?", (ZONE_ID,), http_rows)

    # Web Analytics (RUM).
    rum_ts = []
    for host in ["", *HOSTS]:
        for row in hourly:
            if row["hostname"] == host and (row["granularity"] == "day" or host == ""):
                pv = row["requests"] * 0.21 * (0.9 if host == "api." + ZONE else 1)
                rum_ts.append({"zone_id": ZONE_ID, "hostname": host, "bucket": row["bucket"], "granularity": row["granularity"],
                               "pageviews": round(pv), "visits": round(pv * 0.46), "sampled": 1})
    db.upsert_rum_timeseries(rum_ts)
    pages, rum_dims, vitals = [], [], []
    for range_key, days in RANGES.items():
        for host in ["", *[h for h in HOSTS if not h.startswith("api.")]]:
            pv_total = window_total(days, host) * 0.21
            for path, value in _split(pv_total, PAGES, rng, 0.3):
                pages.append({"zone_id": ZONE_ID, "hostname": host, "range_key": range_key, "path": path, "pageviews": value, "visits": round(value * 0.5)})
            for dim, weights in {
                "country": [(COUNTRY_NAMES[c], w) for c, w in COUNTRIES],
                "device": [("desktop", 0.52), ("mobile", 0.43), ("tablet", 0.05)],
                "browser": [("Chrome", 0.55), ("Safari", 0.27), ("Edge", 0.07), ("Firefox", 0.06), ("Samsung Internet", 0.03), ("Opera", 0.02)],
                "os": [("iOS", 0.29), ("Windows", 0.28), ("macOS", 0.2), ("Android", 0.17), ("Linux", 0.04), ("ChromeOS", 0.02)],
                "referrer": [("(direct)", 0.38), ("www.google.com", 0.27), ("instagram.com", 0.1), ("www.reddit.com", 0.06), ("news.ycombinator.com", 0.04), ("duckduckgo.com", 0.03), ("t.co", 0.03), ("www.bing.com", 0.03), ("newsletter.brightbean.coffee", 0.06)],
                **({"host": [(h, w) for h, w in HOSTS.items() if not h.startswith("api.")]} if not host else {}),
            }.items():
                for key, value in _split(pv_total, weights, rng):
                    rum_dims.append({"zone_id": ZONE_ID, "hostname": host, "range_key": range_key, "dimension": dim, "key": key, "pageviews": value, "visits": round(value * 0.48)})
            for path, _ in PAGES[:10]:
                heavy = path.startswith("/shop") or path == "/checkout"
                ms = 1000  # stored in microseconds
                vitals.append({
                    "zone_id": ZONE_ID, "hostname": host, "range_key": range_key, "path": path,
                    "lcp_p75": rng.uniform(1900, 3100 if heavy else 2300) * ms, "inp_p75": rng.uniform(90, 260 if heavy else 160) * ms,
                    "cls_p75": rng.uniform(0.01, 0.14 if heavy else 0.06), "ttfb_p75": rng.uniform(180, 520) * ms,
                    "lcp_ttfb_p50": rng.uniform(120, 300) * ms, "lcp_resource_load_delay_p50": rng.uniform(80, 400) * ms,
                    "lcp_resource_load_time_p50": rng.uniform(200, 700) * ms, "lcp_element_render_delay_p50": rng.uniform(50, 250) * ms,
                    "inp_input_delay_p50": rng.uniform(4, 20) * ms, "inp_processing_duration_p50": rng.uniform(10, 60) * ms,
                    "inp_presentation_delay_p50": rng.uniform(20, 70) * ms, "connection_p50": rng.uniform(20, 60) * ms,
                    "tls_p50": rng.uniform(15, 45) * ms, "samples": rng.randint(40, 900) * days,
                })
    db.replace_rows("rum_pages", "zone_id=?", (ZONE_ID,), pages)
    db.replace_rows("rum_breakdowns", "zone_id=?", (ZONE_ID,), rum_dims)
    db.replace_rows("web_vitals", "zone_id=?", (ZONE_ID,), vitals)

    # Security.
    probes = ["/wp-login.php", "/.env", "/xmlrpc.php", "/.git/config", "/phpmyadmin/", "/admin/config.php", "/vendor/phpunit/eval-stdin.php"]
    tools = ["", "", "", "python-requests", "curl/", "go-http-client", "zgrab", "nuclei"]
    events = []
    for _ in range(420):
        t = now - timedelta(minutes=rng.randint(1, 60 * 24 * 3))
        bad = rng.random() < 0.7
        events.append({
            "zone_id": ZONE_ID, "datetime": iso_utc(t), "action": rng.choice(["block", "block", "managed_challenge", "jschallenge"]) if bad else "managed_challenge",
            "host": rng.choice(list(HOSTS)), "path": rng.choice(probes) if bad else rng.choice([p for p, _ in PAGES]),
            "country": rng.choice(["RU", "CN", "VN", "US", "NL", "DE", "BR", "IN", "SG"]), "rule_id": rng.choice(["waf-managed-1", "rate-limit-login", "geo-challenge", "bot-fight"]),
            "source": rng.choice(["firewallManaged", "ratelimit", "firewallCustom", "botFight"]), "asn": rng.choice(["14061", "16509", "4134", "45899", "63949"]),
            "client_ip": "", "user_agent": rng.choice(tools).rstrip("/"),
        })
    events.sort(key=lambda e: e["datetime"], reverse=True)
    db.insert_rows("firewall_events", events)
    fw = []
    for range_key, days in RANGES.items():
        n = 140 * days * rng.uniform(0.9, 1.1)
        for host in ["", *HOSTS]:
            scale = 1 if not host else HOSTS[host]
            for dim, weights in {
                "action": [("block", 0.55), ("managed_challenge", 0.3), ("jschallenge", 0.1), ("log", 0.05)],
                "rule": [("waf-managed-1", 0.4), ("rate-limit-login", 0.25), ("bot-fight", 0.22), ("geo-challenge", 0.13)],
                "country": [("RU", 0.2), ("CN", 0.18), ("VN", 0.12), ("US", 0.12), ("NL", 0.09), ("DE", 0.08), ("BR", 0.08), ("IN", 0.07), ("SG", 0.06)],
                **({"host": list(HOSTS.items())} if not host else {}),
            }.items():
                for key, value in _split(n * scale, weights, rng):
                    fw.append({"zone_id": ZONE_ID, "hostname": host, "range_key": range_key, "dimension": dim, "key": key, "events": value})
    db.replace_rows("firewall_breakdowns", "zone_id=?", (ZONE_ID,), fw)

    # DNS.
    dns_ts = [{"zone_id": ZONE_ID, "bucket": iso_utc(now - timedelta(hours=h)), "granularity": "hour",
               "queries": round(380 * _daily_shape((now - timedelta(hours=h)).hour) * rng.uniform(0.85, 1.15))} for h in range(31 * 24, 0, -1)]
    db.replace_rows("dns_timeseries", "zone_id=?", (ZONE_ID,), dns_ts)
    dns_b = []
    for range_key, days in RANGES.items():
        total = 380 * 24 * days
        for dim, weights in {
            "rcode": [("NOERROR", 0.95), ("NXDOMAIN", 0.04), ("SERVFAIL", 0.006), ("REFUSED", 0.004)],
            "type": [("A", 0.46), ("AAAA", 0.3), ("HTTPS", 0.12), ("MX", 0.04), ("TXT", 0.04), ("NS", 0.02), ("CNAME", 0.02)],
            "query": [(h, w) for h, w in HOSTS.items()] + [(f"_dmarc.{ZONE}", 0.02), (f"mail.{ZONE}", 0.03)],
        }.items():
            for key, value in _split(total, weights, rng):
                dns_b.append({"zone_id": ZONE_ID, "range_key": range_key, "dimension": dim, "key": key, "queries": value})
    db.replace_rows("dns_breakdowns", "zone_id=?", (ZONE_ID,), dns_b)

    # Workers.
    workers = []
    for range_key, days in RANGES.items():
        for name, req, err in [("checkout-api", 41000, 0.004), ("image-resizer", 98000, 0.001), ("newsletter-signup", 3200, 0.012)]:
            r = req * days / 7
            workers.append({"account_id": ACCOUNT_ID, "script_name": name, "range_key": range_key, "requests": round(r), "errors": round(r * err),
                            "subrequests": round(r * 1.7), "cpu_p50": rng.uniform(1.2, 4), "cpu_p99": rng.uniform(9, 28),
                            "wall_p50": rng.uniform(12, 40), "wall_p99": rng.uniform(120, 420)})
    db.replace_rows("workers", "account_id=?", (ACCOUNT_ID,), workers)

    # Anomalies, sync history, analysis.
    db.replace_anomalies([
        {"detected_at": iso_utc(now), "zone_id": ZONE_ID, "hostname": f"shop.{ZONE}", "kind": "traffic_spike", "severity": "medium",
         "title": f"Traffic on shop.{ZONE} rose 2.6x for 18 hours", "detail": "Matches the holiday blend launch newsletter.", "metric_value": 2.6, "baseline": 1.0},
        {"detected_at": iso_utc(now), "zone_id": ZONE_ID, "hostname": "", "kind": "probe_paths", "severity": "low",
         "title": "Scanner probes for /.env and /wp-login.php", "detail": "Blocked by the managed WAF ruleset.", "metric_value": 312, "baseline": 0},
    ])
    with db.connect() as conn:
        for i in range(12):
            started = now - timedelta(hours=i)
            conn.execute("INSERT INTO sync_runs(started_at, finished_at, status, error, graphql_cost, graphql_budget, notes) VALUES(?,?,?,?,?,?,?)",
                         (iso_utc(started), iso_utc(started + timedelta(seconds=48)), "ok", "", 119, 300000, ""))
        conn.commit()
    db.set_meta("last_sync_status", "ok")
    db.set_meta("last_sync_notes", [])

    settings = store.load_settings()
    settings.update({"account_id": ACCOUNT_ID, "account_name": "Bright Bean Coffee", "selected_zone_ids": [ZONE_ID],
                     "selected_zone_id": ZONE_ID, "selected_host": "", "range_key": "7d", "workers_enabled": True,
                     "launch_agent_enabled": False, "timezone": "UTC"})
    store.save_settings(settings)
    write_schema()
    write_briefing(settings)
    import json

    store.ANALYSIS_PATH.write_text(json.dumps({
        "summary": "Traffic is up 31% month on month, driven by the shop launch. Cache hit ratio is healthy at 58%. Checkout LCP is the main performance risk.",
        "findings": ["shop.brightbean.coffee doubled its share after the holiday blend launch", "Mobile visitors now make up 43% of pageviews", "HTTP/3 carries a third of requests"],
        "risks": ["Checkout LCP p75 is close to 3 s on mobile", "Steady scanner traffic from a few hosting ASNs"],
        "actions": ["Preload the hero image on /checkout", "Add a rate limit to /subscribe", "Enable Tiered Cache for /shop assets"],
    }, indent=2) + "\n", encoding="utf-8")
    return {"home": str(store.APP_SUPPORT), "zone": ZONE, "http_rows": len(hourly), "events": len(events)}
