"""SQLite store for Cloudflare analytics and AI analysis."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .formatters import display_tzinfo, iso_utc, parse_iso, range_bounds, utc_now
from .store import DB_PATH, ensure_dirs

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS sync_runs (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  started_at TEXT NOT NULL,
  finished_at TEXT,
  status TEXT NOT NULL,
  error TEXT,
  graphql_cost INTEGER,
  graphql_budget INTEGER,
  notes TEXT
);

CREATE TABLE IF NOT EXISTS zones (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  account_id TEXT,
  account_name TEXT,
  plan TEXT,
  status TEXT
);

CREATE TABLE IF NOT EXISTS hosts (
  zone_id TEXT NOT NULL,
  hostname TEXT NOT NULL,
  source TEXT NOT NULL,
  PRIMARY KEY (zone_id, hostname, source)
);

CREATE TABLE IF NOT EXISTS dataset_settings (
  scope TEXT NOT NULL,
  scope_id TEXT NOT NULL,
  dataset TEXT NOT NULL,
  enabled INTEGER,
  not_older_than INTEGER,
  max_duration INTEGER,
  max_page_size INTEGER,
  PRIMARY KEY (scope, scope_id, dataset)
);

CREATE TABLE IF NOT EXISTS http_timeseries (
  zone_id TEXT NOT NULL,
  hostname TEXT NOT NULL,
  bucket TEXT NOT NULL,
  granularity TEXT NOT NULL,
  requests REAL,
  bytes REAL,
  visits REAL,
  uniques REAL,
  cached_requests REAL,
  status_4xx REAL,
  status_5xx REAL,
  sampled INTEGER,
  PRIMARY KEY (zone_id, hostname, bucket, granularity)
);

CREATE TABLE IF NOT EXISTS http_breakdowns (
  zone_id TEXT NOT NULL,
  hostname TEXT NOT NULL,
  range_key TEXT NOT NULL,
  range_start TEXT NOT NULL,
  range_end TEXT NOT NULL,
  dimension TEXT NOT NULL,
  key TEXT NOT NULL,
  requests REAL,
  bytes REAL,
  PRIMARY KEY (zone_id, hostname, range_key, dimension, key)
);

CREATE TABLE IF NOT EXISTS rum_timeseries (
  zone_id TEXT NOT NULL,
  hostname TEXT NOT NULL,
  bucket TEXT NOT NULL,
  granularity TEXT NOT NULL,
  pageviews REAL,
  visits REAL,
  sampled INTEGER,
  PRIMARY KEY (zone_id, hostname, bucket, granularity)
);

CREATE TABLE IF NOT EXISTS rum_pages (
  zone_id TEXT NOT NULL,
  hostname TEXT NOT NULL,
  range_key TEXT NOT NULL,
  path TEXT NOT NULL,
  pageviews REAL,
  visits REAL,
  PRIMARY KEY (zone_id, hostname, range_key, path)
);

CREATE TABLE IF NOT EXISTS rum_breakdowns (
  zone_id TEXT NOT NULL,
  hostname TEXT NOT NULL,
  range_key TEXT NOT NULL,
  dimension TEXT NOT NULL,
  key TEXT NOT NULL,
  pageviews REAL,
  visits REAL,
  PRIMARY KEY (zone_id, hostname, range_key, dimension, key)
);

CREATE TABLE IF NOT EXISTS web_vitals (
  zone_id TEXT NOT NULL,
  hostname TEXT NOT NULL,
  range_key TEXT NOT NULL,
  path TEXT NOT NULL,
  lcp_p75 REAL,
  inp_p75 REAL,
  cls_p75 REAL,
  ttfb_p75 REAL,
  lcp_ttfb_p50 REAL,
  lcp_resource_load_delay_p50 REAL,
  lcp_resource_load_time_p50 REAL,
  lcp_element_render_delay_p50 REAL,
  inp_input_delay_p50 REAL,
  inp_processing_duration_p50 REAL,
  inp_presentation_delay_p50 REAL,
  connection_p50 REAL,
  tls_p50 REAL,
  samples REAL,
  PRIMARY KEY (zone_id, hostname, range_key, path)
);

CREATE TABLE IF NOT EXISTS firewall_events (
  zone_id TEXT NOT NULL,
  datetime TEXT NOT NULL,
  action TEXT,
  host TEXT,
  path TEXT,
  country TEXT,
  rule_id TEXT,
  source TEXT,
  asn TEXT,
  client_ip TEXT,
  user_agent TEXT
);

CREATE TABLE IF NOT EXISTS firewall_breakdowns (
  zone_id TEXT NOT NULL,
  hostname TEXT NOT NULL,
  range_key TEXT NOT NULL,
  dimension TEXT NOT NULL,
  key TEXT NOT NULL,
  events REAL,
  PRIMARY KEY (zone_id, hostname, range_key, dimension, key)
);

CREATE TABLE IF NOT EXISTS dns_timeseries (
  zone_id TEXT NOT NULL,
  bucket TEXT NOT NULL,
  granularity TEXT NOT NULL,
  queries REAL,
  PRIMARY KEY (zone_id, bucket, granularity)
);

CREATE TABLE IF NOT EXISTS dns_breakdowns (
  zone_id TEXT NOT NULL,
  range_key TEXT NOT NULL,
  dimension TEXT NOT NULL,
  key TEXT NOT NULL,
  queries REAL,
  PRIMARY KEY (zone_id, range_key, dimension, key)
);

CREATE TABLE IF NOT EXISTS workers (
  account_id TEXT NOT NULL,
  script_name TEXT NOT NULL,
  range_key TEXT NOT NULL,
  requests REAL,
  errors REAL,
  subrequests REAL,
  cpu_p50 REAL,
  cpu_p99 REAL,
  wall_p50 REAL,
  wall_p99 REAL,
  PRIMARY KEY (account_id, script_name, range_key)
);

CREATE TABLE IF NOT EXISTS anomalies (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  detected_at TEXT NOT NULL,
  zone_id TEXT,
  hostname TEXT,
  kind TEXT NOT NULL,
  severity TEXT NOT NULL,
  title TEXT NOT NULL,
  detail TEXT,
  metric_value REAL,
  baseline REAL
);

CREATE TABLE IF NOT EXISTS analyses (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  written_at TEXT NOT NULL,
  payload TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_http_ts_zone ON http_timeseries (zone_id, hostname, granularity, bucket);
CREATE INDEX IF NOT EXISTS idx_rum_ts_zone ON rum_timeseries (zone_id, hostname, granularity, bucket);
CREATE INDEX IF NOT EXISTS idx_fw_events_zone ON firewall_events (zone_id, datetime);
"""


def connect(path: Path | None = None) -> sqlite3.Connection:
    ensure_dirs()
    db_path = path or DB_PATH
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db(path: Path | None = None) -> None:
    with connect(path) as conn:
        conn.executescript(SCHEMA)
        conn.commit()


def set_meta(key: str, value: Any, conn: sqlite3.Connection | None = None) -> None:
    own = conn is None
    db = conn or connect()
    db.execute(
        "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, json.dumps(value)),
    )
    if own:
        db.commit()
        db.close()


def get_meta(key: str, default: Any = None) -> Any:
    init_db()
    with connect() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except json.JSONDecodeError:
        return default


def start_sync_run() -> int:
    with connect() as conn:
        conn.execute(
            """
            UPDATE sync_runs
            SET status='partial', finished_at=?, error='Interrupted before the previous sync finished.'
            WHERE finished_at IS NULL OR finished_at=''
            """,
            (iso_utc(utc_now()),),
        )
        conn.commit()
    init_db()
    with connect() as conn:
        cursor = conn.execute(
            "INSERT INTO sync_runs(started_at, status) VALUES(?, ?)",
            (iso_utc(utc_now()), "running"),
        )
        conn.commit()
        return int(cursor.lastrowid)


def finish_sync_run(
    run_id: int,
    status: str,
    error: str = "",
    cost: int | None = None,
    budget: int | None = None,
    notes: str = "",
) -> None:
    with connect() as conn:
        conn.execute(
            """
            UPDATE sync_runs
            SET finished_at=?, status=?, error=?, graphql_cost=?, graphql_budget=?, notes=?
            WHERE id=?
            """,
            (iso_utc(utc_now()), status, error, cost, budget, notes, run_id),
        )
        conn.commit()


def replace_zones(zones: list[dict[str, Any]]) -> None:
    init_db()
    with connect() as conn:
        conn.execute("DELETE FROM zones")
        conn.executemany(
            """
            INSERT INTO zones(id, name, account_id, account_name, plan, status)
            VALUES(:id, :name, :account_id, :account_name, :plan, :status)
            """,
            zones,
        )
        conn.commit()


def replace_hosts(zone_id: str, hostnames: list[str], source: str = "http") -> None:
    with connect() as conn:
        conn.execute("DELETE FROM hosts WHERE zone_id=?", (zone_id,))
        conn.executemany(
            "INSERT INTO hosts(zone_id, hostname, source) VALUES(?, ?, ?)",
            [(zone_id, host, source) for host in hostnames if host],
        )
        conn.commit()


def upsert_hosts(rows: Iterable[tuple[str, str, str]]) -> None:
    with connect() as conn:
        conn.executemany(
            """
            INSERT INTO hosts(zone_id, hostname, source) VALUES(?, ?, ?)
            ON CONFLICT(zone_id, hostname, source) DO NOTHING
            """,
            list(rows),
        )
        conn.commit()


def save_dataset_settings(scope: str, scope_id: str, settings: dict[str, dict[str, Any]]) -> None:
    rows = []
    for dataset, info in settings.items():
        rows.append(
            (
                scope,
                scope_id,
                dataset,
                1 if info.get("enabled") else 0,
                info.get("notOlderThan"),
                info.get("maxDuration"),
                info.get("maxPageSize"),
            )
        )
    with connect() as conn:
        conn.executemany(
            """
            INSERT INTO dataset_settings(scope, scope_id, dataset, enabled, not_older_than, max_duration, max_page_size)
            VALUES(?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(scope, scope_id, dataset) DO UPDATE SET
              enabled=excluded.enabled,
              not_older_than=excluded.not_older_than,
              max_duration=excluded.max_duration,
              max_page_size=excluded.max_page_size
            """,
            rows,
        )
        conn.commit()


def dataset_enabled(scope: str, scope_id: str, dataset: str, default: bool = True) -> bool:
    init_db()
    with connect() as conn:
        row = conn.execute(
            "SELECT enabled FROM dataset_settings WHERE scope=? AND scope_id=? AND dataset=?",
            (scope, scope_id, dataset),
        ).fetchone()
    if row is None:
        return default
    return bool(row["enabled"])


WRITABLE_TABLES = frozenset(
    {
        "http_timeseries", "http_breakdowns", "rum_timeseries", "rum_pages", "rum_breakdowns",
        "web_vitals", "firewall_events", "firewall_breakdowns", "dns_timeseries", "dns_breakdowns",
        "workers", "anomalies", "hosts", "zones",
    }
)


def _check_table(table: str) -> None:
    if table not in WRITABLE_TABLES:
        raise ValueError(f"Refusing to write to unknown table {table!r}")


def replace_rows(table: str, where: str, params: tuple[Any, ...], rows: list[dict[str, Any]]) -> None:
    _check_table(table)
    if not rows and not where:
        return
    with connect() as conn:
        conn.execute(f"DELETE FROM {table} WHERE {where}", params)
        if rows:
            columns = list(rows[0].keys())
            placeholders = ", ".join(":" + column for column in columns)
            conn.executemany(
                f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
                rows,
            )
        conn.commit()


def insert_rows(table: str, rows: list[dict[str, Any]]) -> None:
    _check_table(table)
    if not rows:
        return
    columns = list(rows[0].keys())
    placeholders = ", ".join(":" + column for column in columns)
    with connect() as conn:
        conn.executemany(
            f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({placeholders})",
            rows,
        )
        conn.commit()


def upsert_http_timeseries(rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    with connect() as conn:
        conn.executemany(
            """
            INSERT INTO http_timeseries(
              zone_id, hostname, bucket, granularity, requests, bytes, visits, uniques,
              cached_requests, status_4xx, status_5xx, sampled
            ) VALUES (
              :zone_id, :hostname, :bucket, :granularity, :requests, :bytes, :visits, :uniques,
              :cached_requests, :status_4xx, :status_5xx, :sampled
            )
            ON CONFLICT(zone_id, hostname, bucket, granularity) DO UPDATE SET
              requests=excluded.requests,
              bytes=excluded.bytes,
              visits=excluded.visits,
              uniques=excluded.uniques,
              cached_requests=excluded.cached_requests,
              status_4xx=excluded.status_4xx,
              status_5xx=excluded.status_5xx,
              sampled=excluded.sampled
            """,
            rows,
        )
        conn.commit()


def upsert_rum_timeseries(rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    with connect() as conn:
        conn.executemany(
            """
            INSERT INTO rum_timeseries(
              zone_id, hostname, bucket, granularity, pageviews, visits, sampled
            ) VALUES (
              :zone_id, :hostname, :bucket, :granularity, :pageviews, :visits, :sampled
            )
            ON CONFLICT(zone_id, hostname, bucket, granularity) DO UPDATE SET
              pageviews=excluded.pageviews,
              visits=excluded.visits,
              sampled=excluded.sampled
            """,
            rows,
        )
        conn.commit()


def upsert_dns_timeseries(rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    with connect() as conn:
        conn.executemany(
            """
            INSERT INTO dns_timeseries(zone_id, bucket, granularity, queries)
            VALUES (:zone_id, :bucket, :granularity, :queries)
            ON CONFLICT(zone_id, bucket, granularity) DO UPDATE SET queries=excluded.queries
            """,
            rows,
        )
        conn.commit()


def clear_firewall_events(zone_id: str) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM firewall_events WHERE zone_id=?", (zone_id,))
        conn.commit()


def replace_anomalies(rows: list[dict[str, Any]]) -> None:
    with connect() as conn:
        conn.execute("DELETE FROM anomalies")
        if rows:
            conn.executemany(
                """
                INSERT INTO anomalies(
                  detected_at, zone_id, hostname, kind, severity, title, detail, metric_value, baseline
                ) VALUES (
                  :detected_at, :zone_id, :hostname, :kind, :severity, :title, :detail, :metric_value, :baseline
                )
                """,
                rows,
            )
        conn.commit()


def save_analysis(payload: dict[str, Any]) -> None:
    with connect() as conn:
        conn.execute(
            "INSERT INTO analyses(written_at, payload) VALUES(?, ?)",
            (iso_utc(utc_now()), json.dumps(payload)),
        )
        conn.commit()


def fetchall(sql: str, params: tuple[Any, ...] = ()) -> list[dict[str, Any]]:
    init_db()
    with connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def fetchone(sql: str, params: tuple[Any, ...] = ()) -> dict[str, Any] | None:
    init_db()
    with connect() as conn:
        row = conn.execute(sql, params).fetchone()
    return dict(row) if row else None


def list_zones() -> list[dict[str, Any]]:
    return fetchall("SELECT * FROM zones ORDER BY name")


def rum_hosts(zone_id: str) -> list[str]:
    rows = fetchall("SELECT DISTINCT hostname FROM hosts WHERE zone_id=? AND source='rum' ORDER BY hostname", (zone_id,))
    return [str(row["hostname"]) for row in rows if row.get("hostname")]


def list_hosts(zone_id: str = "") -> list[str]:
    if zone_id:
        rows = fetchall(
            "SELECT DISTINCT hostname FROM hosts WHERE zone_id=? ORDER BY hostname",
            (zone_id,),
        )
    else:
        rows = fetchall("SELECT DISTINCT hostname FROM hosts ORDER BY hostname")
    hosts = [str(row["hostname"]) for row in rows if row.get("hostname")]
    if hosts:
        return hosts
    fallback = fetchall(
        """
        SELECT DISTINCT key AS hostname FROM http_breakdowns
        WHERE dimension='host' AND (?='' OR zone_id=?)
        ORDER BY key
        """,
        (zone_id, zone_id),
    )
    cleaned = []
    for row in fallback:
        host = str(row.get("hostname") or "")
        if host.count(":") == 1 and host.rsplit(":", 1)[-1].isdigit():
            host = host.rsplit(":", 1)[0]
        if host and host not in cleaned:
            cleaned.append(host)
    return cleaned


def latest_sync() -> dict[str, Any] | None:
    return fetchone(
        """
        SELECT * FROM sync_runs
        WHERE finished_at IS NOT NULL AND finished_at != ''
        ORDER BY id DESC LIMIT 1
        """
    ) or fetchone("SELECT * FROM sync_runs ORDER BY id DESC LIMIT 1")


def list_sync_runs(limit: int = 40) -> list[dict[str, Any]]:
    return fetchall("SELECT * FROM sync_runs ORDER BY id DESC LIMIT ?", (limit,))


def _host_clause(hostname: str) -> tuple[str, tuple[Any, ...]]:
    if hostname:
        return " AND hostname=?", (hostname,)
    return " AND hostname=''", ()


def http_series(zone_id: str, hostname: str, start: datetime, end: datetime, granularity: str) -> list[dict[str, Any]]:
    host_sql, host_params = _host_clause(hostname)
    return fetchall(
        f"""
        SELECT * FROM http_timeseries
        WHERE zone_id=? {host_sql} AND granularity=? AND bucket>=? AND bucket<=?
        ORDER BY bucket
        """,
        (zone_id, *host_params, granularity, iso_utc(start), iso_utc(end)),
    )


def weekday_hour_matrix(zone_id: str, hostname: str, start: datetime, end: datetime) -> list[list[float]]:
    grid = [[0.0 for _ in range(24)] for _ in range(7)]
    for row in http_series(zone_id, hostname, start, end, "hour"):
        stamp = parse_iso(str(row.get("bucket") or ""))
        local = stamp.astimezone(display_tzinfo())
        grid[local.weekday()][local.hour] += float(row.get("requests") or 0)
    return grid


def rum_series(zone_id: str, hostname: str, start: datetime, end: datetime, granularity: str) -> list[dict[str, Any]]:
    host_sql, host_params = _host_clause(hostname)
    return fetchall(
        f"""
        SELECT * FROM rum_timeseries
        WHERE zone_id=? {host_sql} AND granularity=? AND bucket>=? AND bucket<=?
        ORDER BY bucket
        """,
        (zone_id, *host_params, granularity, iso_utc(start), iso_utc(end)),
    )


def sum_http(zone_id: str, hostname: str, start: datetime, end: datetime) -> dict[str, float]:
    span_hours = max(0.0, (end - start).total_seconds() / 3600.0)
    hourly = http_series(zone_id, hostname, start, end, "hour")
    daily = http_series(zone_id, hostname, start, end, "day")
    hourly_covers = False
    if hourly:
        first = parse_iso(str(hourly[0].get("bucket") or start.isoformat()))
        last = parse_iso(str(hourly[-1].get("bucket") or end.isoformat()))
        hourly_covers = first <= start + timedelta(hours=2) and last >= end - timedelta(hours=3)
    # Hourly adaptive data only covers the recent window. Prefer daily rollups
    # for longer comparisons when hourly history is incomplete.
    if span_hours > 36 and daily and not hourly_covers:
        series = daily
    else:
        series = hourly or daily
    totals = {
        "requests": 0.0,
        "bytes": 0.0,
        "visits": 0.0,
        "uniques": 0.0,
        "cached_requests": 0.0,
        "status_4xx": 0.0,
        "status_5xx": 0.0,
    }
    for row in series:
        for key in totals:
            totals[key] += float(row.get(key) or 0)
    if series is daily and hourly:
        hourly_totals = {key: 0.0 for key in totals}
        for row in hourly:
            for key in hourly_totals:
                hourly_totals[key] += float(row.get(key) or 0)
        for key in ("cached_requests", "status_4xx", "status_5xx", "uniques"):
            if totals[key] == 0 and hourly_totals[key]:
                totals[key] = hourly_totals[key]
    return totals


def sum_rum(zone_id: str, hostname: str, start: datetime, end: datetime) -> dict[str, float]:
    series = rum_series(zone_id, hostname, start, end, "hour")
    if not series:
        series = rum_series(zone_id, hostname, start, end, "day")
    totals = {"pageviews": 0.0, "visits": 0.0}
    for row in series:
        totals["pageviews"] += float(row.get("pageviews") or 0)
        totals["visits"] += float(row.get("visits") or 0)
    return totals


def breakdowns(table: str, zone_id: str, hostname: str, range_key: str, dimension: str, path_prefix: str = "") -> list[dict[str, Any]]:
    host = hostname or ""
    rows = fetchall(
        f"""
        SELECT * FROM {table}
        WHERE zone_id=? AND hostname=? AND range_key=? AND dimension=?
        ORDER BY requests DESC
        """,
        (zone_id, host, range_key, dimension),
    ) if table == "http_breakdowns" else fetchall(
        f"""
        SELECT * FROM {table}
        WHERE zone_id=? AND hostname=? AND range_key=? AND dimension=?
        ORDER BY pageviews DESC
        """,
        (zone_id, host, range_key, dimension),
    )
    if table == "http_breakdowns" and not rows and host:
        rows = fetchall(
            """
            SELECT * FROM http_breakdowns
            WHERE zone_id=? AND hostname='' AND range_key=? AND dimension=?
            ORDER BY requests DESC
            """,
            (zone_id, range_key, dimension),
        )
    if table != "http_breakdowns" and not rows and host:
        rows = fetchall(
            f"""
            SELECT * FROM {table}
            WHERE zone_id=? AND hostname='' AND range_key=? AND dimension=?
            ORDER BY pageviews DESC
            """,
            (zone_id, range_key, dimension),
        )
    if path_prefix and dimension == "path":
        key_name = "key"
        rows = [row for row in rows if str(row.get(key_name) or "").startswith(path_prefix)]
    return rows


def rum_pages(zone_id: str, hostname: str, range_key: str, path_prefix: str = "") -> list[dict[str, Any]]:
    rows = fetchall(
        """
        SELECT * FROM rum_pages
        WHERE zone_id=? AND hostname=? AND range_key=?
        ORDER BY pageviews DESC
        """,
        (zone_id, hostname or "", range_key),
    )
    if not rows and hostname:
        rows = fetchall(
            """
            SELECT * FROM rum_pages
            WHERE zone_id=? AND hostname='' AND range_key=?
            ORDER BY pageviews DESC
            """,
            (zone_id, range_key),
        )
        rows = [row for row in rows if True]
    if path_prefix:
        rows = [row for row in rows if str(row.get("path") or "").startswith(path_prefix)]
    if hostname:
        # Prefer host-specific rows already stored; zone-wide fallback stays usable.
        pass
    return rows


def web_vitals_rows(zone_id: str, hostname: str, range_key: str, path_prefix: str = "") -> list[dict[str, Any]]:
    rows = fetchall(
        """
        SELECT * FROM web_vitals
        WHERE zone_id=? AND hostname=? AND range_key=?
        ORDER BY samples DESC
        """,
        (zone_id, hostname or "", range_key),
    )
    if path_prefix:
        rows = [row for row in rows if str(row.get("path") or "").startswith(path_prefix)]
    return rows


def firewall_rows(zone_id: str, hostname: str, range_key: str, dimension: str) -> list[dict[str, Any]]:
    return fetchall(
        """
        SELECT * FROM firewall_breakdowns
        WHERE zone_id=? AND hostname=? AND range_key=? AND dimension=?
        ORDER BY events DESC
        """,
        (zone_id, hostname or "", range_key, dimension),
    )


def firewall_events(zone_id: str, hostname: str = "", limit: int = 80) -> list[dict[str, Any]]:
    if hostname:
        return fetchall(
            """
            SELECT * FROM firewall_events
            WHERE zone_id=? AND host=?
            ORDER BY datetime DESC LIMIT ?
            """,
            (zone_id, hostname, limit),
        )
    return fetchall(
        "SELECT * FROM firewall_events WHERE zone_id=? ORDER BY datetime DESC LIMIT ?",
        (zone_id, limit),
    )


def dns_series(zone_id: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
    return fetchall(
        """
        SELECT * FROM dns_timeseries
        WHERE zone_id=? AND bucket>=? AND bucket<=?
        ORDER BY bucket
        """,
        (zone_id, iso_utc(start), iso_utc(end)),
    )


def dns_breakdown_rows(zone_id: str, range_key: str, dimension: str) -> list[dict[str, Any]]:
    return fetchall(
        """
        SELECT * FROM dns_breakdowns
        WHERE zone_id=? AND range_key=? AND dimension=?
        ORDER BY queries DESC
        """,
        (zone_id, range_key, dimension),
    )


def worker_rows(account_id: str, range_key: str) -> list[dict[str, Any]]:
    return fetchall(
        """
        SELECT * FROM workers
        WHERE account_id=? AND range_key=?
        ORDER BY requests DESC
        """,
        (account_id, range_key),
    )


def anomaly_rows() -> list[dict[str, Any]]:
    return fetchall("SELECT * FROM anomalies ORDER BY detected_at DESC, id DESC")


def host_totals(zone_id: str, range_key: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
    hosts = list_hosts(zone_id)
    rows = []
    for hostname in hosts:
        http = sum_http(zone_id, hostname, start, end)
        rum = sum_rum(zone_id, hostname, start, end)
        rows.append(
            {
                "hostname": hostname,
                "requests": http["requests"],
                "bytes": http["bytes"],
                "pageviews": rum["pageviews"],
                "visits": rum["visits"],
            }
        )
    rows.sort(key=lambda item: item["requests"], reverse=True)
    if rows and any(float(item["requests"] or 0) for item in rows):
        return rows
    fallback = []
    for item in breakdowns("http_breakdowns", zone_id, "", range_key, "host"):
        fallback.append(
            {
                "hostname": item.get("key"),
                "requests": item.get("requests") or 0,
                "bytes": item.get("bytes") or 0,
                "pageviews": 0,
                "visits": 0,
            }
        )
    return fallback


def previous_window(start: datetime, end: datetime) -> tuple[datetime, datetime]:
    delta = end - start
    return start - delta, start


def overview_payload(settings: dict[str, Any]) -> dict[str, Any]:
    zone_id = settings.get("selected_zone_id") or ""
    hostname = settings.get("selected_host") or ""
    range_key = settings.get("range_key") or "7d"
    start, end = range_bounds(range_key, settings.get("custom_start") or "", settings.get("custom_end") or "")
    prev_start, prev_end = previous_window(start, end)
    current_http = sum_http(zone_id, hostname, start, end) if zone_id else {}
    previous_http = sum_http(zone_id, hostname, prev_start, prev_end) if zone_id else {}
    current_rum = sum_rum(zone_id, hostname, start, end) if zone_id else {}
    previous_rum = sum_rum(zone_id, hostname, prev_start, prev_end) if zone_id else {}
    granularity = "hour" if range_key == "24h" else "hour"
    http_points = http_series(zone_id, hostname, start, end, granularity) if zone_id else []
    if not http_points and zone_id:
        http_points = http_series(zone_id, hostname, start, end, "day")
    rum_points = rum_series(zone_id, hostname, start, end, granularity) if zone_id else []
    if not rum_points and zone_id:
        rum_points = rum_series(zone_id, hostname, start, end, "day")
    return {
        "zone_id": zone_id,
        "hostname": hostname,
        "range_key": range_key,
        "start": iso_utc(start),
        "end": iso_utc(end),
        "http": current_http,
        "http_prev": previous_http,
        "rum": current_rum,
        "rum_prev": previous_rum,
        "http_series": http_points,
        "rum_series": rum_points,
        "sync": latest_sync(),
    }
