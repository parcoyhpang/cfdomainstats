"""Pull Cloudflare analytics into SQLite and refresh the AI briefing."""

from __future__ import annotations

import fcntl
import os
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from typing import Any

from . import db
from .anomalies import detect_anomalies
from .briefing import write_briefing, write_schema
from .cloudflare import CloudflareClient, CloudflareError
from .formatters import iso_utc, parse_iso, utc_now
from .keychain import get_api_token
from .notifications import notify
from .probes import SCANNER_UA
from .store import LOCK_PATH, ensure_dirs, load_settings, save_settings

ZONE_DATASETS = [
    "httpRequestsAdaptiveGroups",
    "httpRequests1hGroups",
    "httpRequests1dGroups",
    "firewallEventsAdaptive",
    "firewallEventsAdaptiveGroups",
    "dnsAnalyticsAdaptiveGroups",
]
ACCOUNT_DATASETS = [
    "rumPageloadEventsAdaptiveGroups",
    "rumWebVitalsEventsAdaptiveGroups",
    "rumPerformanceEventsAdaptiveGroups",
    "workersInvocationsAdaptive",
]
RANGE_WINDOWS = {
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


def _num(value: Any) -> float:
    try:
        if value is None:
            return 0.0
        return float(value)
    except (TypeError, ValueError):
        return 0.0


def _normalize_host(value: Any) -> str:
    host = str(value or "").strip()
    if host.count(":") == 1 and host.rsplit(":", 1)[-1].isdigit():
        return host.rsplit(":", 1)[0]
    return host


def _user_agent(value: Any, keep_full: bool) -> str:
    """Full UA only with the privacy opt-in; otherwise just a known scanner tool name."""
    text = str(value or "")
    if keep_full:
        return text
    match = SCANNER_UA.search(text)
    return match.group(1).lower() if match else ""


def _merge_rows(rows: list[dict[str, Any]], keys: tuple[str, ...], sums: tuple[str, ...]) -> list[dict[str, Any]]:
    """Collapse rows sharing a primary key (e.g. the same path on two hosts) by summing metrics."""
    merged: dict[tuple, dict[str, Any]] = {}
    for row in rows:
        k = tuple(row.get(name) for name in keys)
        if k in merged:
            for name in sums:
                merged[k][name] = _num(merged[k].get(name)) + _num(row.get(name))
        else:
            merged[k] = dict(row)
    return list(merged.values())


def _bucket(value: Any) -> str:
    text = str(value or "")
    if not text:
        return ""
    if len(text) == 10 and text[4] == "-":
        return text + "T00:00:00Z"
    if text.endswith("Z") or "+" in text:
        return iso_utc(parse_iso(text))
    return text


def _enabled(settings: dict[str, dict[str, Any]], name: str, default: bool = True) -> bool:
    info = settings.get(name)
    if not info:
        return default
    return bool(info.get("enabled"))


def _older_than(settings: dict[str, dict[str, Any]], name: str, fallback_days: int = 31) -> datetime:
    info = settings.get(name) or {}
    seconds = info.get("notOlderThan")
    now = utc_now()
    if isinstance(seconds, (int, float)) and seconds > 0:
        return now - timedelta(seconds=int(seconds) - 60)
    return now - timedelta(days=fallback_days)


def _window_start(settings: dict[str, dict[str, Any]], name: str, now: datetime, requested: timedelta) -> datetime:
    start = now - requested
    info = settings.get(name) or {}
    older = info.get("notOlderThan")
    duration = info.get("maxDuration")
    if isinstance(older, (int, float)) and older > 0:
        start = max(start, now - timedelta(seconds=max(60, int(older) - 120)))
    if isinstance(duration, (int, float)) and duration > 0:
        start = max(start, now - timedelta(seconds=max(60, int(duration) - 120)))
    return start


def _zones_payload(data: dict[str, Any]) -> dict[str, Any]:
    zones = ((data.get("viewer") or {}).get("zones") or [])
    return zones[0] if zones else {}


def _accounts_payload(data: dict[str, Any]) -> dict[str, Any]:
    accounts = ((data.get("viewer") or {}).get("accounts") or [])
    return accounts[0] if accounts else {}


def _safe(label: str, notes: list[str], fn: Callable[[], None]) -> None:
    try:
        fn()
    except CloudflareError as exc:
        notes.append(f"{label}: {exc}")
    except Exception as exc:  # noqa: BLE001 — keep sync going if one dataset fails
        notes.append(f"{label}: {exc}")


def discover(client: CloudflareClient, settings: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    client.verify_token()
    accounts = client.list_accounts()
    account_id = settings.get("account_id") or (accounts[0]["id"] if accounts else "")
    account_name = ""
    for account in accounts:
        if account["id"] == account_id:
            account_name = account["name"]
            break
    if not account_id and accounts:
        account_id = accounts[0]["id"]
        account_name = accounts[0]["name"]
    zones = client.list_zones(account_id)
    if not account_id and zones:
        # Tokens without "Account Settings: Read" cannot list accounts, but every
        # zone carries its owning account, which is all the RUM/Workers queries need.
        account_id = zones[0].get("account_id") or ""
        account_name = zones[0].get("account_name") or ""
    db.replace_zones(zones)
    settings["account_id"] = account_id
    settings["account_name"] = account_name
    selected = [zone_id for zone_id in settings.get("selected_zone_ids") or [] if zone_id]
    if not selected:
        selected = [zone["id"] for zone in zones]
        settings["selected_zone_ids"] = selected
    if not settings.get("selected_zone_id") and selected:
        settings["selected_zone_id"] = selected[0]
    save_settings(settings)
    return zones, settings


def _http_hourly(client: CloudflareClient, zone_id: str, start: datetime, end: datetime, hostname: str = "") -> list[dict[str, Any]]:
    host_filter = ', clientRequestHTTPHost: $host' if hostname else ""
    variables: dict[str, Any] = {"zoneTag": zone_id, "start": iso_utc(start), "end": iso_utc(end)}
    if hostname:
        variables["host"] = hostname
    query = f"""
    query HttpHourly($zoneTag: string!, $start: Time!, $end: Time!{', $host: string!' if hostname else ''}) {{
      viewer {{
        zones(filter: {{ zoneTag: $zoneTag }}) {{
          httpRequestsAdaptiveGroups(
            filter: {{ datetime_geq: $start, datetime_lt: $end{host_filter} }}
            limit: 10000
            orderBy: [datetimeHour_ASC]
          ) {{
            count
            sum {{ edgeResponseBytes visits }}
            ratio {{ status4xx status5xx }}
            dimensions {{ datetimeHour }}
          }}
        }}
      }}
    }}
    """
    data = client.graphql(query, variables)
    rows = []
    for item in _zones_payload(data).get("httpRequestsAdaptiveGroups") or []:
        dims = item.get("dimensions") or {}
        summed = item.get("sum") or {}
        ratio = item.get("ratio") or {}
        requests = _num(item.get("count"))
        rows.append(
            {
                "zone_id": zone_id,
                "hostname": hostname,
                "bucket": _bucket(dims.get("datetimeHour")),
                "granularity": "hour",
                "requests": requests,
                "bytes": _num(summed.get("edgeResponseBytes")),
                "visits": _num(summed.get("visits")),
                "uniques": 0.0,
                "cached_requests": 0.0,
                "status_4xx": requests * _num(ratio.get("status4xx")),
                "status_5xx": requests * _num(ratio.get("status5xx")),
                "sampled": 1,
            }
        )
    return rows


def _http_daily_rollup(client: CloudflareClient, zone_id: str, start: datetime, end: datetime) -> list[dict[str, Any]]:
    query = """
    query HttpDaily($zoneTag: string!, $start: Time!, $end: Time!) {
      viewer {
        zones(filter: { zoneTag: $zoneTag }) {
          httpRequests1dGroups(
            filter: { datetime_geq: $start, datetime_lt: $end }
            limit: 1000
            orderBy: [date_ASC]
          ) {
            dimensions { date }
            sum { requests bytes cachedRequests pageViews }
            uniq { uniques }
          }
        }
      }
    }
    """
    data = client.graphql(query, {"zoneTag": zone_id, "start": iso_utc(start), "end": iso_utc(end)})
    rows = []
    for item in _zones_payload(data).get("httpRequests1dGroups") or []:
        dims = item.get("dimensions") or {}
        summed = item.get("sum") or {}
        uniq = item.get("uniq") or {}
        rows.append(
            {
                "zone_id": zone_id,
                "hostname": "",
                "bucket": _bucket(dims.get("date") or item.get("date")),
                "granularity": "day",
                "requests": _num(summed.get("requests") or item.get("requests")),
                "bytes": _num(summed.get("bytes") or item.get("bytes")),
                "visits": _num(summed.get("pageViews")),
                "uniques": _num(uniq.get("uniques")),
                "cached_requests": _num(summed.get("cachedRequests")),
                "status_4xx": 0.0,
                "status_5xx": 0.0,
                "sampled": 0,
            }
        )
    return rows


def _http_hosts(client: CloudflareClient, zone_id: str, start: datetime, end: datetime) -> list[str]:
    query = """
    query HttpHosts($zoneTag: string!, $start: Time!, $end: Time!) {
      viewer {
        zones(filter: { zoneTag: $zoneTag }) {
          httpRequestsAdaptiveGroups(
            filter: { datetime_geq: $start, datetime_lt: $end }
            limit: 200
            orderBy: [count_DESC]
          ) {
            count
            dimensions { clientRequestHTTPHost }
          }
        }
      }
    }
    """
    data = client.graphql(query, {"zoneTag": zone_id, "start": iso_utc(start), "end": iso_utc(end)})
    hosts = []
    for item in _zones_payload(data).get("httpRequestsAdaptiveGroups") or []:
        host = _normalize_host((item.get("dimensions") or {}).get("clientRequestHTTPHost"))
        if host and host not in hosts:
            hosts.append(host)
    return hosts


def _http_breakdown(
    client: CloudflareClient,
    zone_id: str,
    start: datetime,
    end: datetime,
    dimension: str,
    hostname: str = "",
    extra_filter: str = "",
) -> list[dict[str, Any]]:
    host_filter = ", clientRequestHTTPHost: $host" if hostname else ""
    variables: dict[str, Any] = {"zoneTag": zone_id, "start": iso_utc(start), "end": iso_utc(end)}
    var_decl = "$zoneTag: string!, $start: Time!, $end: Time!"
    if hostname:
        variables["host"] = hostname
        var_decl += ", $host: string!"
    query = f"""
    query HttpBreak({var_decl}) {{
      viewer {{
        zones(filter: {{ zoneTag: $zoneTag }}) {{
          httpRequestsAdaptiveGroups(
            filter: {{ datetime_geq: $start, datetime_lt: $end{host_filter}{extra_filter} }}
            limit: 100
            orderBy: [count_DESC]
          ) {{
            count
            sum {{ edgeResponseBytes }}
            dimensions {{ {dimension} }}
          }}
        }}
      }}
    }}
    """
    data = client.graphql(query, variables)
    rows = []
    for item in _zones_payload(data).get("httpRequestsAdaptiveGroups") or []:
        key = (item.get("dimensions") or {}).get(dimension)
        rows.append(
            {
                "key": "" if key is None else str(key),
                "requests": _num(item.get("count")),
                "bytes": _num((item.get("sum") or {}).get("edgeResponseBytes")),
            }
        )
    return rows


def _rum_batch(
    client: CloudflareClient,
    account_id: str,
    start: datetime,
    end: datetime,
    hostname: str,
    parts: dict[str, tuple[list[str], int]],
) -> dict[str, list[dict[str, Any]]]:
    """Run several rumPageloadEventsAdaptiveGroups breakdowns in ONE GraphQL request.

    ``parts`` maps an alias to (dimensions, limit). Cloudflare rate-limits per
    request, so aliasing keeps a full sync well under the account quota.
    """
    variables: dict[str, Any] = {"accountTag": account_id, "start": iso_utc(start), "end": iso_utc(end)}
    var_decl = "$accountTag: string!, $start: Time!, $end: Time!"
    host_filter = ""
    if hostname:
        host_filter = ", requestHost: $host"
        variables["host"] = hostname
        var_decl += ", $host: string!"
    fields = "\n".join(
        f"""{alias}: rumPageloadEventsAdaptiveGroups(
            filter: {{ datetime_geq: $start, datetime_lt: $end{host_filter} }}
            limit: {int(limit)}
            orderBy: [count_DESC]
          ) {{ count sum {{ visits }} dimensions {{ {' '.join(dims)} }} }}"""
        for alias, (dims, limit) in parts.items()
    )
    query = f"""
    query RumBatch({var_decl}) {{
      viewer {{
        accounts(filter: {{ accountTag: $accountTag }}) {{
          {fields}
        }}
      }}
    }}
    """
    payload = _accounts_payload(client.graphql(query, variables))
    return {alias: list(payload.get(alias) or []) for alias in parts}


def _rum_query(
    client: CloudflareClient,
    account_id: str,
    start: datetime,
    end: datetime,
    dimensions: list[str],
    hostname: str = "",
    limit: int = 200,
    order: str = "count_DESC",
    extra_filter: str = "",
    hosts: list[str] | None = None,
) -> list[dict[str, Any]]:
    dim_fields = " ".join(dimensions)
    host_filter = ""
    variables: dict[str, Any] = {
        "accountTag": account_id,
        "start": iso_utc(start),
        "end": iso_utc(end),
    }
    var_decl = "$accountTag: string!, $start: Time!, $end: Time!"
    if hostname:
        host_filter = ", requestHost: $host"
        variables["host"] = hostname
        var_decl += ", $host: string!"
    elif hosts:
        host_filter = ", requestHost_in: $hosts"
        variables["hosts"] = hosts
        var_decl += ", $hosts: [string!]"
    query = f"""
    query Rum({var_decl}) {{
      viewer {{
        accounts(filter: {{ accountTag: $accountTag }}) {{
          rumPageloadEventsAdaptiveGroups(
            filter: {{ datetime_geq: $start, datetime_lt: $end{host_filter}{extra_filter} }}
            limit: {int(limit)}
            orderBy: [{order}]
          ) {{
            count
            sum {{ visits }}
            dimensions {{ {dim_fields} }}
          }}
        }}
      }}
    }}
    """
    data = client.graphql(query, variables)
    return list(_accounts_payload(data).get("rumPageloadEventsAdaptiveGroups") or [])


def _vitals_query(
    client: CloudflareClient,
    account_id: str,
    dataset: str,
    start: datetime,
    end: datetime,
    hostname: str,
    fields: str,
) -> list[dict[str, Any]]:
    host_filter = ", requestHost: $host" if hostname else ""
    variables: dict[str, Any] = {
        "accountTag": account_id,
        "start": iso_utc(start),
        "end": iso_utc(end),
    }
    var_decl = "$accountTag: string!, $start: Time!, $end: Time!"
    if hostname:
        variables["host"] = hostname
        var_decl += ", $host: string!"
    query = f"""
    query Vitals({var_decl}) {{
      viewer {{
        accounts(filter: {{ accountTag: $accountTag }}) {{
          {dataset}(
            filter: {{ datetime_geq: $start, datetime_lt: $end{host_filter} }}
            limit: 50
            orderBy: [count_DESC]
          ) {{
            count
            dimensions {{ requestPath }}
            quantiles {{ {fields} }}
          }}
        }}
      }}
    }}
    """
    data = client.graphql(query, variables)
    return list(_accounts_payload(data).get(dataset) or [])


def _sync_http(client: CloudflareClient, zone: dict[str, Any], settings_map: dict[str, dict[str, Any]], notes: list[str]) -> list[str]:
    zone_id = zone["id"]
    now = utc_now()
    start_31 = _window_start(settings_map, "httpRequestsAdaptiveGroups", now, timedelta(days=30))
    start_7 = now - timedelta(days=7)
    start_24 = now - timedelta(hours=24)
    hosts: list[str] = []

    def pull_hourly() -> None:
        db.upsert_http_timeseries(_http_hourly(client, zone_id, start_7, now, ""))

    def pull_daily() -> None:
        if _enabled(settings_map, "httpRequests1dGroups", default=True):
            try:
                db.upsert_http_timeseries(_http_daily_rollup(client, zone_id, start_31, now))
                return
            except CloudflareError:
                pass
        # Fallback: daily adaptive totals.
        query = """
        query HttpDailyAdaptive($zoneTag: string!, $start: Time!, $end: Time!) {
          viewer {
            zones(filter: { zoneTag: $zoneTag }) {
              httpRequestsAdaptiveGroups(
                filter: { datetime_geq: $start, datetime_lt: $end }
                limit: 1000
                orderBy: [date_ASC]
              ) {
                count
                sum { edgeResponseBytes visits }
                dimensions { date }
              }
            }
          }
        }
        """
        data = client.graphql(query, {"zoneTag": zone_id, "start": iso_utc(start_31), "end": iso_utc(now)})
        rows = []
        for item in _zones_payload(data).get("httpRequestsAdaptiveGroups") or []:
            dims = item.get("dimensions") or {}
            summed = item.get("sum") or {}
            rows.append(
                {
                    "zone_id": zone_id,
                    "hostname": "",
                    "bucket": _bucket(dims.get("date")),
                    "granularity": "day",
                    "requests": _num(item.get("count")),
                    "bytes": _num(summed.get("edgeResponseBytes")),
                    "visits": _num(summed.get("visits")),
                    "uniques": 0.0,
                    "cached_requests": 0.0,
                    "status_4xx": 0.0,
                    "status_5xx": 0.0,
                    "sampled": 1,
                }
            )
        db.upsert_http_timeseries(rows)

    def pull_hosts() -> None:
        nonlocal hosts
        hosts = _http_hosts(client, zone_id, start_31, now)
        db.replace_hosts(zone_id, hosts)
        for host in hosts[:8]:
            db.upsert_http_timeseries(_http_hourly(client, zone_id, start_24, now, host))
            query = """
            query HostDaily($zoneTag: string!, $start: Time!, $end: Time!, $host: string!) {
              viewer {
                zones(filter: { zoneTag: $zoneTag }) {
                  httpRequestsAdaptiveGroups(
                    filter: { datetime_geq: $start, datetime_lt: $end, clientRequestHTTPHost: $host }
                    limit: 1000
                    orderBy: [date_ASC]
                  ) {
                    count
                    sum { edgeResponseBytes visits }
                    dimensions { date }
                  }
                }
              }
            }
            """
            data = client.graphql(
                query,
                {"zoneTag": zone_id, "start": iso_utc(start_31), "end": iso_utc(now), "host": host},
            )
            rows = []
            for item in _zones_payload(data).get("httpRequestsAdaptiveGroups") or []:
                dims = item.get("dimensions") or {}
                summed = item.get("sum") or {}
                rows.append(
                    {
                        "zone_id": zone_id,
                        "hostname": host,
                        "bucket": _bucket(dims.get("date")),
                        "granularity": "day",
                        "requests": _num(item.get("count")),
                        "bytes": _num(summed.get("edgeResponseBytes")),
                        "visits": _num(summed.get("visits")),
                        "uniques": 0.0,
                        "cached_requests": 0.0,
                        "status_4xx": 0.0,
                        "status_5xx": 0.0,
                        "sampled": 1,
                    }
                )
            db.upsert_http_timeseries(rows)

    def pull_breakdowns() -> None:
        nonlocal hosts
        dimensions = {
            "path": "clientRequestPath",
            "country": "clientCountryName",
            "cache": "cacheStatus",
            "status": "edgeResponseStatus",
            "device": "clientDeviceType",
            "host": "clientRequestHTTPHost",
        }
        extra_dimensions = {
            "method": "clientRequestHTTPMethodName",
            "colo": "coloCode",
            "protocol": "clientRequestHTTPProtocol",
        }
        targets = [""]
        stored = []
        failures = 0
        for range_key, delta in RANGE_WINDOWS.items():
            start = _window_start(settings_map, "httpRequestsAdaptiveGroups", now, delta)
            current_dims = dict(dimensions)
            if range_key == "7d":
                current_dims.update(extra_dimensions)
            for host in targets:
                for dim_name, dim_field in current_dims.items():
                    if dim_name == "host" and host:
                        continue
                    try:
                        items = _http_breakdown(client, zone_id, start, now, dim_field, host)
                    except CloudflareError as exc:
                        failures += 1
                        notes.append(f"HTTP {dim_name} {range_key}: {exc}")
                        continue
                    for item in items:
                        stored.append(
                            {
                                "zone_id": zone_id,
                                "hostname": host,
                                "range_key": range_key,
                                "range_start": iso_utc(start),
                                "range_end": iso_utc(now),
                                "dimension": dim_name,
                                "key": item["key"] or "(none)",
                                "requests": item["requests"],
                                "bytes": item["bytes"],
                            }
                        )
        if stored and failures < 6:
            db.replace_rows("http_breakdowns", "zone_id=?", (zone_id,), stored)
        elif stored:
            notes.append("HTTP breakdowns: kept the previous snapshot because too many dimension queries failed.")
        else:
            notes.append("HTTP breakdowns: kept the previous snapshot because Cloudflare returned no rows.")
        discovered = []
        for row in stored:
            if row.get("dimension") != "host" or row.get("range_key") != "7d":
                continue
            host = str(row.get("key") or "").strip()
            if host.count(":") == 1 and host.rsplit(":", 1)[-1].isdigit():
                host = host.rsplit(":", 1)[0]
            host = _normalize_host(host)
            if host and host not in discovered:
                discovered.append(host)
        if discovered:
            db.replace_hosts(zone_id, discovered)
            if not hosts:
                hosts = discovered

    _safe("HTTP hourly", notes, pull_hourly)
    _safe("HTTP daily", notes, pull_daily)
    _safe("HTTP hosts", notes, pull_hosts)
    _safe("HTTP breakdowns", notes, pull_breakdowns)
    if not hosts:
        hosts = db.list_hosts(zone_id)
    return hosts


def _sync_rum(
    client: CloudflareClient,
    account_id: str,
    zone: dict[str, Any],
    hosts: list[str],
    settings_map: dict[str, dict[str, Any]],
    notes: list[str],
) -> None:
    if not _enabled(settings_map, "rumPageloadEventsAdaptiveGroups", default=True):
        notes.append("RUM pageviews are not enabled for this account.")
        return
    zone_id = zone["id"]
    zone_name = zone["name"]
    now = utc_now()
    start_31 = now - timedelta(days=31)
    zone_hosts = [host for host in hosts if host == zone_name or host.endswith("." + zone_name)]
    if not zone_hosts:
        zone_hosts = [zone_name]

    rum_hosts: list[str] = []

    def pull_series() -> None:
        rows = []
        discovered = _rum_query(client, account_id, start_31, now, ["requestHost"], "", 200, "count_DESC")
        for item in discovered:
            host = str((item.get("dimensions") or {}).get("requestHost") or "").strip()
            if host and (host == zone_name or host.endswith("." + zone_name)):
                rum_hosts.append(host)
        if not rum_hosts:
            rum_hosts.extend(zone_hosts)
        db.upsert_hosts((zone_id, host, "rum") for host in rum_hosts)
        items = _rum_query(
            client, account_id, start_31, now, ["date"], "", 1000, "date_ASC", hosts=rum_hosts
        )
        for item in items:
            dims = item.get("dimensions") or {}
            rows.append(
                {
                    "zone_id": zone_id,
                    "hostname": "",
                    "bucket": _bucket(dims.get("date")),
                    "granularity": "day",
                    "pageviews": _num(item.get("count")),
                    "visits": _num((item.get("sum") or {}).get("visits")),
                    "sampled": 1,
                }
            )
        start_7 = now - timedelta(days=7)
        hourly = _rum_query(
            client, account_id, start_7, now, ["datetimeHour"], "", 1000, "datetimeHour_ASC", hosts=rum_hosts
        )
        for item in hourly:
            dims = item.get("dimensions") or {}
            rows.append(
                {
                    "zone_id": zone_id,
                    "hostname": "",
                    "bucket": _bucket(dims.get("datetimeHour")),
                    "granularity": "hour",
                    "pageviews": _num(item.get("count")),
                    "visits": _num((item.get("sum") or {}).get("visits")),
                    "sampled": 1,
                }
            )
        for host in rum_hosts[:12]:
            daily = _rum_query(client, account_id, start_31, now, ["date"], host, 1000, "date_ASC")
            for item in daily:
                dims = item.get("dimensions") or {}
                rows.append(
                    {
                        "zone_id": zone_id,
                        "hostname": host,
                        "bucket": _bucket(dims.get("date")),
                        "granularity": "day",
                        "pageviews": _num(item.get("count")),
                        "visits": _num((item.get("sum") or {}).get("visits")),
                        "sampled": 1,
                    }
                )
        db.upsert_rum_timeseries(rows)

    def pull_pages_and_dims() -> None:
        page_rows = []
        dim_rows = []
        dimensions = {
            "referrer": "refererHost",
            "country": "countryName",
            "device": "deviceType",
            "browser": "userAgentBrowser",
            "os": "userAgentOS",
            "host": "requestHost",
        }
        targets = [""] + rum_hosts[:8]
        for range_key, delta in RANGE_WINDOWS.items():
            start = now - delta
            for host in targets:
                parts: dict[str, tuple[list[str], int]] = {"pages": (["requestHost", "requestPath"], 100)}
                for dim_name, dim_field in dimensions.items():
                    if not (dim_name == "host" and host):
                        parts[dim_name] = ([dim_field], 80)
                batch = _rum_batch(client, account_id, start, now, host, parts)
                pages = batch["pages"]
                for item in pages:
                    dims = item.get("dimensions") or {}
                    page_host = str(dims.get("requestHost") or host or "")
                    if host == "" and page_host and not (
                        page_host == zone_name or page_host.endswith("." + zone_name)
                    ):
                        continue
                    page_rows.append(
                        {
                            "zone_id": zone_id,
                            "hostname": host,
                            "range_key": range_key,
                            "path": str(dims.get("requestPath") or "/"),
                            "pageviews": _num(item.get("count")),
                            "visits": _num((item.get("sum") or {}).get("visits")),
                        }
                    )
                for dim_name, dim_field in dimensions.items():
                    if dim_name not in batch:
                        continue
                    items = batch[dim_name]
                    for item in items:
                        key = (item.get("dimensions") or {}).get(dim_field)
                        dim_rows.append(
                            {
                                "zone_id": zone_id,
                                "hostname": host,
                                "range_key": range_key,
                                "dimension": dim_name,
                                "key": "(direct)" if key in (None, "") else str(key),
                                "pageviews": _num(item.get("count")),
                                "visits": _num((item.get("sum") or {}).get("visits")),
                            }
                        )
        db.replace_rows("rum_pages", "zone_id=?", (zone_id,), _merge_rows(page_rows, ("zone_id", "hostname", "range_key", "path"), ("pageviews", "visits")))
        db.replace_rows("rum_breakdowns", "zone_id=?", (zone_id,), dim_rows)

    _safe("RUM series", notes, pull_series)
    _safe("RUM pages", notes, pull_pages_and_dims)


def _sync_vitals(
    client: CloudflareClient,
    account_id: str,
    zone: dict[str, Any],
    hosts: list[str],
    account_settings: dict[str, dict[str, Any]],
    notes: list[str],
) -> None:
    zone_id = zone["id"]
    zone_name = zone["name"]
    now = utc_now()
    zone_hosts = [host for host in hosts if host == zone_name or host.endswith("." + zone_name)] or [""]
    vitals_ok = _enabled(account_settings, "rumWebVitalsEventsAdaptiveGroups", default=True)
    perf_ok = _enabled(account_settings, "rumPerformanceEventsAdaptiveGroups", default=True)
    if not vitals_ok and not perf_ok:
        notes.append("Core Web Vitals datasets are not enabled for this account.")
        return

    def pull() -> None:
        rows = []
        with_rum = set(db.rum_hosts(zone_id))
        candidates = [host for host in zone_hosts if host and (not with_rum or host in with_rum)]
        targets = [""] + candidates[:15]
        for range_key, delta in RANGE_WINDOWS.items():
            start = now - delta
            for host in targets:
                merged: dict[str, dict[str, Any]] = {}
                if vitals_ok:
                    try:
                        items = _vitals_query(
                            client,
                            account_id,
                            "rumWebVitalsEventsAdaptiveGroups",
                            start,
                            now,
                            host,
                            """
                            largestContentfulPaintP75
                            interactionToNextPaintP75
                            cumulativeLayoutShiftP75
                            timeToFirstByteP75
                            lcpResourceLoadDelayP50
                            lcpResourceLoadTimeP50
                            lcpElementRenderDelayP50
                            inpInputDelayP50
                            inpProcessingDurationP50
                            inpPresentationDelayP50
                            """,
                        )
                    except CloudflareError:
                        items = _vitals_query(
                            client,
                            account_id,
                            "rumWebVitalsEventsAdaptiveGroups",
                            start,
                            now,
                            host,
                            """
                            largestContentfulPaintP75
                            interactionToNextPaintP75
                            cumulativeLayoutShiftP75
                            """,
                        )
                    for item in items:
                        path = str((item.get("dimensions") or {}).get("requestPath") or "/")
                        quantiles = item.get("quantiles") or {}
                        merged[path] = {
                            "zone_id": zone_id,
                            "hostname": host,
                            "range_key": range_key,
                            "path": path,
                            "lcp_p75": _num(quantiles.get("largestContentfulPaintP75")),
                            "inp_p75": _num(quantiles.get("interactionToNextPaintP75")),
                            "cls_p75": _num(quantiles.get("cumulativeLayoutShiftP75")),
                            "ttfb_p75": _num(quantiles.get("timeToFirstByteP75")),
                            "lcp_ttfb_p50": 0.0,
                            "lcp_resource_load_delay_p50": _num(quantiles.get("lcpResourceLoadDelayP50")),
                            "lcp_resource_load_time_p50": _num(quantiles.get("lcpResourceLoadTimeP50")),
                            "lcp_element_render_delay_p50": _num(quantiles.get("lcpElementRenderDelayP50")),
                            "inp_input_delay_p50": _num(quantiles.get("inpInputDelayP50")),
                            "inp_processing_duration_p50": _num(quantiles.get("inpProcessingDurationP50")),
                            "inp_presentation_delay_p50": _num(quantiles.get("inpPresentationDelayP50")),
                            "connection_p50": 0.0,
                            "tls_p50": 0.0,
                            "samples": _num(item.get("count")),
                        }
                if perf_ok:
                    try:
                        perf_items = _vitals_query(
                            client,
                            account_id,
                            "rumPerformanceEventsAdaptiveGroups",
                            start,
                            now,
                            host,
                            "timeToFirstByteP75 connectionTimeWithoutTLSP50 tlsTimeP50 pageLoadTimeP75",
                        )
                    except CloudflareError:
                        perf_items = []
                    for item in perf_items:
                        path = str((item.get("dimensions") or {}).get("requestPath") or "/")
                        quantiles = item.get("quantiles") or {}
                        row = merged.setdefault(
                            path,
                            {
                                "zone_id": zone_id,
                                "hostname": host,
                                "range_key": range_key,
                                "path": path,
                                "lcp_p75": 0.0,
                                "inp_p75": 0.0,
                                "cls_p75": 0.0,
                                "ttfb_p75": 0.0,
                                "lcp_ttfb_p50": 0.0,
                                "lcp_resource_load_delay_p50": 0.0,
                                "lcp_resource_load_time_p50": 0.0,
                                "lcp_element_render_delay_p50": 0.0,
                                "inp_input_delay_p50": 0.0,
                                "inp_processing_duration_p50": 0.0,
                                "inp_presentation_delay_p50": 0.0,
                                "connection_p50": 0.0,
                                "tls_p50": 0.0,
                                "samples": _num(item.get("count")),
                            },
                        )
                        if not row.get("ttfb_p75"):
                            row["ttfb_p75"] = _num(quantiles.get("timeToFirstByteP75"))
                        row["connection_p50"] = _num(quantiles.get("connectionTimeWithoutTLSP50"))
                        row["tls_p50"] = _num(quantiles.get("tlsTimeP50"))
                rows.extend(merged.values())
        db.replace_rows("web_vitals", "zone_id=?", (zone_id,), rows)

    _safe("Web vitals", notes, pull)


def _sync_firewall(
    client: CloudflareClient,
    zone: dict[str, Any],
    settings_map: dict[str, dict[str, Any]],
    store_ips: bool,
    notes: list[str],
) -> None:
    zone_id = zone["id"]
    now = utc_now()

    def pull_events() -> None:
        if not _enabled(settings_map, "firewallEventsAdaptive", default=True):
            return
        start = now - timedelta(days=7)
        query = """
        query FirewallEvents($zoneTag: string!, $start: Time!, $end: Time!) {
          viewer {
            zones(filter: { zoneTag: $zoneTag }) {
              firewallEventsAdaptive(
                filter: { datetime_geq: $start, datetime_lt: $end }
                limit: 500
                orderBy: [datetime_DESC]
              ) {
                action
                datetime
                clientCountryName
                clientRequestHTTPHost
                clientRequestPath
                ruleId
                source
                clientAsn
                clientIP
                userAgent
              }
            }
          }
        }
        """
        data = client.graphql(query, {"zoneTag": zone_id, "start": iso_utc(start), "end": iso_utc(now)})
        db.clear_firewall_events(zone_id)
        rows = []
        for item in _zones_payload(data).get("firewallEventsAdaptive") or []:
            rows.append(
                {
                    "zone_id": zone_id,
                    "datetime": _bucket(item.get("datetime")),
                    "action": item.get("action") or "",
                    "host": item.get("clientRequestHTTPHost") or "",
                    "path": item.get("clientRequestPath") or "",
                    "country": item.get("clientCountryName") or "",
                    "rule_id": item.get("ruleId") or "",
                    "source": item.get("source") or "",
                    "asn": str(item.get("clientAsn") or ""),
                    "client_ip": (item.get("clientIP") or "") if store_ips else "",
                    "user_agent": _user_agent(item.get("userAgent"), store_ips),
                }
            )
        db.insert_rows("firewall_events", rows)

    def pull_groups() -> None:
        stored = []
        use_groups = _enabled(settings_map, "firewallEventsAdaptiveGroups", default=False)
        for range_key, delta in RANGE_WINDOWS.items():
            start = now - delta
            dimensions = [("action", "action"), ("rule", "ruleId"), ("country", "clientCountryName"), ("host", "clientRequestHTTPHost")]
            if use_groups:
                for dim_name, dim_field in dimensions:
                    query = f"""
                    query FwGroups($zoneTag: string!, $start: Time!, $end: Time!) {{
                      viewer {{
                        zones(filter: {{ zoneTag: $zoneTag }}) {{
                          firewallEventsAdaptiveGroups(
                            filter: {{ datetime_geq: $start, datetime_lt: $end }}
                            limit: 50
                            orderBy: [count_DESC]
                          ) {{
                            count
                            dimensions {{ {dim_field} }}
                          }}
                        }}
                      }}
                    }}
                    """
                    try:
                        data = client.graphql(
                            query, {"zoneTag": zone_id, "start": iso_utc(start), "end": iso_utc(now)}
                        )
                    except CloudflareError as exc:
                        notes.append(f"Firewall groups {dim_name}: {exc}")
                        use_groups = False
                        break
                    for item in _zones_payload(data).get("firewallEventsAdaptiveGroups") or []:
                        key = (item.get("dimensions") or {}).get(dim_field)
                        stored.append(
                            {
                                "zone_id": zone_id,
                                "hostname": "",
                                "range_key": range_key,
                                "dimension": dim_name,
                                "key": "(none)" if key in (None, "") else str(key),
                                "events": _num(item.get("count")),
                            }
                        )
            if not use_groups:
                events = db.firewall_events(zone_id, "", 500)
                buckets: dict[tuple[str, str], float] = {}
                start_iso = iso_utc(start)
                for event in events:
                    if str(event.get("datetime") or "") < start_iso:
                        continue
                    mapping = {
                        "action": event.get("action"),
                        "rule": event.get("rule_id"),
                        "country": event.get("country"),
                        "host": event.get("host"),
                    }
                    for dim_name, value in mapping.items():
                        key = (dim_name, str(value or "(none)"))
                        buckets[key] = buckets.get(key, 0) + 1
                for (dim_name, key), count in buckets.items():
                    stored.append(
                        {
                            "zone_id": zone_id,
                            "hostname": "",
                            "range_key": range_key,
                            "dimension": dim_name,
                            "key": key,
                            "events": count,
                        }
                    )
        db.replace_rows("firewall_breakdowns", "zone_id=?", (zone_id,), stored)

    _safe("Firewall events", notes, pull_events)
    _safe("Firewall breakdowns", notes, pull_groups)


def _sync_dns(client: CloudflareClient, zone: dict[str, Any], settings_map: dict[str, dict[str, Any]], notes: list[str]) -> None:
    if not _enabled(settings_map, "dnsAnalyticsAdaptiveGroups", default=True):
        notes.append(f"DNS analytics unavailable for {zone['name']}.")
        return
    zone_id = zone["id"]
    now = utc_now()
    start = now - timedelta(days=7)

    def pull() -> None:
        query = """
        query DnsSeries($zoneTag: string!, $start: Time!, $end: Time!) {
          viewer {
            zones(filter: { zoneTag: $zoneTag }) {
              dnsAnalyticsAdaptiveGroups(
                filter: { datetime_geq: $start, datetime_lt: $end }
                limit: 1000
                orderBy: [datetimeHour_ASC]
              ) {
                count
                dimensions { datetimeHour }
              }
            }
          }
        }
        """
        data = client.graphql(query, {"zoneTag": zone_id, "start": iso_utc(start), "end": iso_utc(now)})
        rows = []
        for item in _zones_payload(data).get("dnsAnalyticsAdaptiveGroups") or []:
            dims = item.get("dimensions") or {}
            rows.append(
                {
                    "zone_id": zone_id,
                    "bucket": _bucket(dims.get("datetimeHour")),
                    "granularity": "hour",
                    "queries": _num(item.get("count")),
                }
            )
        db.upsert_dns_timeseries(rows)
        stored = []
        for range_key, delta in RANGE_WINDOWS.items():
            range_start = now - delta
            for dim_name, dim_field in (("query", "queryName"), ("type", "queryType"), ("rcode", "responseCode")):
                q = f"""
                query DnsBreak($zoneTag: string!, $start: Time!, $end: Time!) {{
                  viewer {{
                    zones(filter: {{ zoneTag: $zoneTag }}) {{
                      dnsAnalyticsAdaptiveGroups(
                        filter: {{ datetime_geq: $start, datetime_lt: $end }}
                        limit: 50
                        orderBy: [count_DESC]
                      ) {{
                        count
                        dimensions {{ {dim_field} }}
                      }}
                    }}
                  }}
                }}
                """
                try:
                    payload = client.graphql(
                        q, {"zoneTag": zone_id, "start": iso_utc(range_start), "end": iso_utc(now)}
                    )
                except CloudflareError as exc:
                    notes.append(f"DNS {dim_name}: {exc}")
                    continue
                for item in _zones_payload(payload).get("dnsAnalyticsAdaptiveGroups") or []:
                    key = (item.get("dimensions") or {}).get(dim_field)
                    stored.append(
                        {
                            "zone_id": zone_id,
                            "range_key": range_key,
                            "dimension": dim_name,
                            "key": "(none)" if key in (None, "") else str(key),
                            "queries": _num(item.get("count")),
                        }
                    )
        db.replace_rows("dns_breakdowns", "zone_id=?", (zone_id,), stored)

    _safe("DNS", notes, pull)


def _sync_workers(
    client: CloudflareClient,
    account_id: str,
    account_settings: dict[str, dict[str, Any]],
    notes: list[str],
) -> bool:
    if not account_id or not _enabled(account_settings, "workersInvocationsAdaptive", default=False):
        return False
    now = utc_now()
    found = False

    def pull() -> None:
        nonlocal found
        rows = []
        for range_key, delta in RANGE_WINDOWS.items():
            start = now - delta
            query = """
            query Workers($accountTag: string!, $start: Time!, $end: Time!) {
              viewer {
                accounts(filter: { accountTag: $accountTag }) {
                  workersInvocationsAdaptive(
                    filter: { datetime_geq: $start, datetime_lt: $end }
                    limit: 100
                    orderBy: [sum_requests_DESC]
                  ) {
                    sum { requests errors subrequests }
                    quantiles { cpuTimeP50 cpuTimeP99 wallTimeP50 wallTimeP99 }
                    dimensions { scriptName }
                  }
                }
              }
            }
            """
            data = client.graphql(
                query, {"accountTag": account_id, "start": iso_utc(start), "end": iso_utc(now)}
            )
            for item in _accounts_payload(data).get("workersInvocationsAdaptive") or []:
                found = True
                summed = item.get("sum") or {}
                quantiles = item.get("quantiles") or {}
                rows.append(
                    {
                        "account_id": account_id,
                        "script_name": str((item.get("dimensions") or {}).get("scriptName") or "(unnamed)"),
                        "range_key": range_key,
                        "requests": _num(summed.get("requests")),
                        "errors": _num(summed.get("errors")),
                        "subrequests": _num(summed.get("subrequests")),
                        "cpu_p50": _num(quantiles.get("cpuTimeP50")),
                        "cpu_p99": _num(quantiles.get("cpuTimeP99")),
                        "wall_p50": _num(quantiles.get("wallTimeP50")),
                        "wall_p99": _num(quantiles.get("wallTimeP99")),
                    }
                )
        db.replace_rows("workers", "account_id=?", (account_id,), rows)

    _safe("Workers", notes, pull)
    return found


class SyncBusyError(RuntimeError):
    """Raised when another process already holds the sync lock."""


@contextmanager
def sync_lock() -> Iterator[None]:
    """Cross-process lock so the app and the LaunchAgent never sync at once."""
    ensure_dirs()
    handle = open(LOCK_PATH, "w")
    try:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise SyncBusyError("A sync is already running. Try again in a minute.") from exc
        handle.write(str(os.getpid()))
        handle.flush()
        yield
    finally:
        handle.close()


def sync_all(progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    with sync_lock():
        return _sync_all(progress)


def _sync_all(progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    db.init_db()
    write_schema()
    settings = load_settings()
    token = get_api_token()
    run_id = db.start_sync_run()
    notes: list[str] = []
    client: CloudflareClient | None = None

    def report(message: str) -> None:
        if progress:
            progress(message)

    try:
        if not token:
            raise CloudflareError("Add a Cloudflare API token in Settings.")
        client = CloudflareClient(token)
        report("Checking Cloudflare token…")
        zones, settings = discover(client, settings)
        selected_ids = set(settings.get("selected_zone_ids") or [zone["id"] for zone in zones])
        selected_zones = [zone for zone in zones if zone["id"] in selected_ids] or zones
        account_id = settings.get("account_id") or ""
        account_settings = {}
        if account_id:
            try:
                account_settings = client.account_settings(account_id, ACCOUNT_DATASETS)
                db.save_dataset_settings("account", account_id, account_settings)
            except CloudflareError as exc:
                notes.append(f"Account settings: {exc}")
        all_hosts: list[str] = []
        for zone in selected_zones:
            report(f"Syncing {zone['name']}…")
            zone_settings = {}
            try:
                zone_settings = client.zone_settings(zone["id"], ZONE_DATASETS)
                db.save_dataset_settings("zone", zone["id"], zone_settings)
            except CloudflareError as exc:
                notes.append(f"{zone['name']} settings: {exc}")
            hosts = _sync_http(client, zone, zone_settings, notes)
            all_hosts.extend(hosts)
            _sync_rum(client, account_id, zone, hosts, account_settings, notes)
            _sync_vitals(client, account_id, zone, hosts, account_settings, notes)
            _sync_firewall(client, zone, zone_settings, bool(settings.get("store_client_ips")), notes)
            _sync_dns(client, zone, zone_settings, notes)
        workers_found = _sync_workers(client, account_id, account_settings, notes)
        settings["workers_enabled"] = workers_found
        save_settings(settings)
        report("Detecting anomalies…")
        anomalies = detect_anomalies(settings)
        db.replace_anomalies(anomalies)
        report("Writing AI briefing…")
        write_briefing(settings)
        status = "ok" if not notes else "partial"
        db.finish_sync_run(
            run_id,
            status,
            "",
            client.last_cost,
            client.last_budget,
            " | ".join(notes)[:4000],
        )
        db.set_meta("last_sync_status", status)
        db.set_meta("last_sync_notes", notes)
        if settings.get("notify_anomalies"):
            severe = [item for item in anomalies if item.get("severity") == "high"]
            if severe:
                notify("CF Domain Stats", severe[0]["title"])
        return {
            "status": status,
            "zones": [zone["name"] for zone in selected_zones],
            "hosts": sorted(set(all_hosts)),
            "notes": notes,
            "anomalies": len(anomalies),
        }
    except Exception as exc:
        db.finish_sync_run(run_id, "error", str(exc), getattr(client, "last_cost", None), getattr(client, "last_budget", None))
        if settings.get("notify_sync_failure"):
            notify("CF Domain Stats", f"Sync failed: {exc}")
        raise
