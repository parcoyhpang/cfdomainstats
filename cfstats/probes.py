"""Investigative probes over local Cloudflare analytics."""

from __future__ import annotations

import re
from collections import Counter
from typing import Any

from . import db
from .formatters import format_bytes, format_int, format_percent
from .geo import country_label

PROBE_PATH = re.compile(
    r"("
    r"/\.env|/\.git|/\.aws|/\.svn|/\.ds_store|"
    r"/wp-|/xmlrpc|/phpmyadmin|/adminer|/vendor/phpunit|"
    r"/admin|/config\.php|/backup|/actuator|/cgi-bin|"
    r"\.php$|\.bak$|\.sql$|/owa/|/boaform|/hnap1"
    r")",
    re.IGNORECASE,
)
SCANNER_UA = re.compile(
    r"(python-requests|curl/|wget/|sqlmap|nikto|nmap|masscan|zgrab|nuclei|dirbuster|go-http-client)",
    re.IGNORECASE,
)
ORIGIN_ERRORS = {"520", "521", "522", "523", "524", "525", "526", "530"}


def _share(part: float, total: float) -> str:
    if total <= 0:
        return "—"
    return format_percent(part / total)


def run_probes(zone_id: str, hostname: str, range_key: str) -> dict[str, Any]:
    paths = db.breakdowns("http_breakdowns", zone_id, hostname, range_key, "path")
    statuses = db.breakdowns("http_breakdowns", zone_id, hostname, range_key, "status")
    countries = db.breakdowns("http_breakdowns", zone_id, hostname, range_key, "country")
    hosts = db.breakdowns("http_breakdowns", zone_id, "", range_key, "host")
    asns = db.breakdowns("http_breakdowns", zone_id, hostname, range_key, "asn")
    methods = db.breakdowns("http_breakdowns", zone_id, hostname, range_key, "method") or db.breakdowns("http_breakdowns", zone_id, hostname, "7d", "method")
    colos = db.breakdowns("http_breakdowns", zone_id, hostname, range_key, "colo") or db.breakdowns("http_breakdowns", zone_id, hostname, "7d", "colo")
    protocols = db.breakdowns("http_breakdowns", zone_id, hostname, range_key, "protocol") or db.breakdowns("http_breakdowns", zone_id, hostname, "7d", "protocol")
    cache = db.breakdowns("http_breakdowns", zone_id, hostname, range_key, "cache")
    devices = db.breakdowns("http_breakdowns", zone_id, hostname, range_key, "device")
    events = db.firewall_events(zone_id, hostname, 500)
    dns_codes = db.dns_breakdown_rows(zone_id, range_key, "rcode")
    dns_names = db.dns_breakdown_rows(zone_id, range_key, "query")

    total_requests = sum(float(row.get("requests") or 0) for row in statuses) or sum(
        float(row.get("requests") or 0) for row in paths
    )
    findings: list[dict[str, str]] = []
    probe_paths = []
    for row in paths:
        path = str(row.get("key") or "")
        if PROBE_PATH.search(path):
            probe_paths.append(
                {
                    "path": path,
                    "requests": format_int(row.get("requests")),
                    "bytes": format_bytes(row.get("bytes")),
                    "share": _share(float(row.get("requests") or 0), total_requests),
                }
            )
    if probe_paths:
        findings.append(
            {
                "severity": "high",
                "probe": "Secret and admin paths",
                "detail": f"{len(probe_paths)} probe-like paths received traffic, led by {probe_paths[0]['path']}.",
            }
        )

    error_rows = []
    origin_rows = []
    for row in statuses:
        code = str(row.get("key") or "")
        item = {
            "status": code,
            "requests": format_int(row.get("requests")),
            "bytes": format_bytes(row.get("bytes")),
            "share": _share(float(row.get("requests") or 0), total_requests),
        }
        if code.startswith("4") or code.startswith("5"):
            error_rows.append(item)
        if code in ORIGIN_ERRORS:
            origin_rows.append(item)
    if origin_rows:
        findings.append(
            {
                "severity": "high",
                "probe": "Origin TLS / gateway errors",
                "detail": "Cloudflare returned " + ", ".join(f"{row['status']} ({row['requests']})" for row in origin_rows[:4]) + ".",
            }
        )
    elif error_rows:
        top = error_rows[0]
        findings.append(
            {
                "severity": "medium",
                "probe": "Error status concentration",
                "detail": f"HTTP {top['status']} is the largest error class at {top['requests']} requests ({top['share']}).",
            }
        )

    scanners = []
    fw_paths: Counter[str] = Counter()
    fw_asn: Counter[str] = Counter()
    fw_country: Counter[str] = Counter()
    fw_ua: Counter[str] = Counter()
    for event in events:
        path = str(event.get("path") or "")
        ua = str(event.get("user_agent") or "")
        fw_paths[path] += 1
        fw_asn[str(event.get("asn") or "unknown")] += 1
        fw_country[str(event.get("country") or "unknown")] += 1
        fw_ua[ua[:80] or "(empty)"] += 1
        if SCANNER_UA.search(ua) or PROBE_PATH.search(path):
            scanners.append(event)
    if scanners:
        findings.append(
            {
                "severity": "high",
                "probe": "Scanner or exploit traffic",
                "detail": f"{len(scanners)} recent firewall events look like scanners or secret-path probes.",
            }
        )

    nxdomain = next((row for row in dns_codes if str(row.get("key") or "").upper() == "NXDOMAIN"), None)
    if nxdomain and float(nxdomain.get("queries") or 0) >= 50:
        findings.append(
            {
                "severity": "medium",
                "probe": "DNS NXDOMAIN volume",
                "detail": f"{format_int(nxdomain.get('queries'))} NXDOMAIN answers in this range. Check stale records and random subdomain scans.",
            }
        )

    cache_total = sum(float(row.get("requests") or 0) for row in cache) or 1
    misses = sum(float(row.get("requests") or 0) for row in cache if str(row.get("key") or "").lower() in {"miss", "expired", "bypass", "dynamic", "none"})
    if misses / cache_total >= 0.7:
        findings.append(
            {
                "severity": "low",
                "probe": "Low cache efficiency",
                "detail": f"{format_percent(misses / cache_total)} of requests were not cache hits.",
            }
        )

    method_total = sum(float(row.get("requests") or 0) for row in methods) or 1
    write_methods = [
        row
        for row in methods
        if str(row.get("key") or "").upper() in {"PUT", "DELETE", "PATCH", "TRACE", "CONNECT"}
    ]
    write_count = sum(float(row.get("requests") or 0) for row in write_methods)
    if write_count >= 1:
        findings.append(
            {
                "severity": "medium" if write_count >= 20 else "low",
                "probe": "Write or unusual HTTP methods",
                "detail": ", ".join(
                    f"{row.get('key')} {format_int(row.get('requests'))}" for row in write_methods
                )
                + f" ({_share(write_count, method_total)} of method-tagged requests).",
            }
        )

    colo_total = sum(float(row.get("requests") or 0) for row in colos) or 1
    if colos:
        top_colo = colos[0]
        colo_share = float(top_colo.get("requests") or 0) / colo_total
        if colo_share >= 0.55:
            findings.append(
                {
                    "severity": "low",
                    "probe": "Colo concentration",
                    "detail": f"{top_colo.get('key')} handled {format_percent(colo_share)} of colo-tagged requests.",
                }
            )

    proto_total = sum(float(row.get("requests") or 0) for row in protocols) or 1
    legacy = [
        row
        for row in protocols
        if str(row.get("key") or "").upper() in {"HTTP/1.0", "HTTP/1"}
    ]
    legacy_count = sum(float(row.get("requests") or 0) for row in legacy)
    if legacy_count >= 10:
        findings.append(
            {
                "severity": "low",
                "probe": "Legacy HTTP protocol",
                "detail": f"{format_int(legacy_count)} requests used HTTP/1.0 ({_share(legacy_count, proto_total)}).",
            }
        )

    host_rows = db.breakdowns("http_breakdowns", zone_id, "", range_key, "host")
    host_total = sum(float(row.get("requests") or 0) for row in host_rows) or 1
    if host_rows:
        top_host = host_rows[0]
        host_share = float(top_host.get("requests") or 0) / host_total
        if host_share >= 0.7 and len(host_rows) > 1:
            findings.append(
                {
                    "severity": "low",
                    "probe": "Host concentration",
                    "detail": f"{top_host.get('key')} accounted for {format_percent(host_share)} of host-tagged requests.",
                }
            )

    country_total = sum(float(row.get("requests") or 0) for row in countries) or 1
    if countries:
        top_country = countries[0]
        country_share = float(top_country.get("requests") or 0) / country_total
        if country_share >= 0.5:
            findings.append(
                {
                    "severity": "medium" if country_share >= 0.7 else "low",
                    "probe": "Country concentration",
                    "detail": f"{country_label(top_country.get('key'))} produced {format_percent(country_share)} of country-tagged requests.",
                }
            )

    device_total = sum(float(row.get("requests") or 0) for row in devices) or 1
    unknown_devices = sum(
        float(row.get("requests") or 0)
        for row in devices
        if str(row.get("key") or "").lower() in {"", "unknown", "other"}
    )
    if unknown_devices / device_total >= 0.25:
        findings.append(
            {
                "severity": "low",
                "probe": "Unknown client devices",
                "detail": f"{format_percent(unknown_devices / device_total)} of device-tagged requests had no recognized device type.",
            }
        )

    top_fw_country = fw_country.most_common(1)
    fw_total = sum(fw_country.values()) or 1
    if top_fw_country and top_fw_country[0][1] / fw_total >= 0.4:
        findings.append(
            {
                "severity": "medium",
                "probe": "Firewall country cluster",
                "detail": f"{country_label(top_fw_country[0][0])} accounts for {format_int(top_fw_country[0][1])} of {format_int(fw_total)} recent firewall events.",
            }
        )

    heavy = sorted(paths, key=lambda row: float(row.get("bytes") or 0), reverse=True)[:12]
    unusual_dns = [
        row
        for row in dns_names
        if str(row.get("key") or "").count(".") >= 4 or len(str(row.get("key") or "")) > 48
    ][:12]

    return {
        "findings": findings,
        "probe_paths": probe_paths[:40],
        "errors": error_rows,
        "origin_errors": origin_rows,
        "countries": [
            {
                "country": row.get("key"),
                "requests": format_int(row.get("requests")),
                "bytes": format_bytes(row.get("bytes")),
                "share": _share(float(row.get("requests") or 0), total_requests),
            }
            for row in countries[:20]
        ],
        "hosts": [
            {
                "hostname": row.get("key"),
                "requests": format_int(row.get("requests")),
                "bytes": format_bytes(row.get("bytes")),
            }
            for row in hosts[:20]
        ],
        "asns": (
            [
                {"asn": row.get("key"), "requests": format_int(row.get("requests")), "bytes": format_bytes(row.get("bytes"))}
                for row in asns[:20]
            ]
            or [{"asn": key, "requests": format_int(value), "bytes": "firewall"} for key, value in fw_asn.most_common(20)]
        ),
        "methods": [
            {"method": row.get("key"), "requests": format_int(row.get("requests"))}
            for row in methods
        ],
        "protocols": [
            {"protocol": row.get("key"), "requests": format_int(row.get("requests"))}
            for row in protocols
        ],
        "colos": [
            {"colo": row.get("key"), "requests": format_int(row.get("requests"))}
            for row in colos[:15]
        ],
        "heavy_paths": [
            {"path": row.get("key"), "bytes": format_bytes(row.get("bytes")), "requests": format_int(row.get("requests"))}
            for row in heavy
        ],
        "firewall_paths": [{"path": key or "/", "events": format_int(value)} for key, value in fw_paths.most_common(15)],
        "firewall_asn": [{"asn": key, "events": format_int(value)} for key, value in fw_asn.most_common(12)],
        "firewall_country": [{"country": key, "events": format_int(value)} for key, value in fw_country.most_common(12)],
        "firewall_ua": [{"agent": key, "events": format_int(value)} for key, value in fw_ua.most_common(12)],
        "dns_odd": [{"name": row.get("key"), "queries": format_int(row.get("queries"))} for row in unusual_dns],
        "alert_countries": [code for code, _count in fw_country.most_common(8)],
    }


def detail_for(kind: str, row: dict[str, Any], zone_id: str, hostname: str, range_key: str) -> dict[str, Any]:
    key = str(
        row.get("path")
        or row.get("hostname")
        or row.get("country")
        or row.get("name")
        or row.get("status")
        or row.get("key")
        or row.get("asn")
        or row.get("probe")
        or row.get("method")
        or row.get("protocol")
        or row.get("colo")
        or ""
    )
    lines = [f"{label}: {value}" for label, value in row.items() if value not in (None, "")]
    related = []
    needles = [key] if key else []
    if kind == "probe":
        needles.extend(item.rstrip(".,;:") for item in re.findall(r"(/[^\s,]+)", str(row.get("detail") or "")))
        needles.extend(str(item.get("path") or "") for item in (row.get("_paths") or []) if isinstance(item, dict))
    if kind in {"path", "probe", "firewall"} and any(needles):
        for event in db.firewall_events(zone_id, hostname, 200):
            path = str(event.get("path") or "")
            host = str(event.get("host") or "")
            if any(needle and (needle in path or needle == host) for needle in needles):
                related.append(
                    f"{event.get('datetime')} · {event.get('action')} · {event.get('country')} · {event.get('path')}"
                )
    if kind == "country" and key:
        key = str(row.get("country") or row.get("_code") or key)
        if "(" in key and key.endswith(")"):
            key = key.rsplit("(", 1)[-1].rstrip(")")
        events = [event for event in db.firewall_events(zone_id, hostname, 200) if str(event.get("country") or "") == key]
        related = [
            f"{event.get('action')} · {event.get('host')}{event.get('path')} · ASN {event.get('asn')}"
            for event in events[:12]
        ]
        country_row = next(
            (item for item in db.breakdowns("http_breakdowns", zone_id, hostname, range_key, "country") if str(item.get("key")) == key),
            None,
        )
        if country_row:
            lines.append(f"HTTP requests: {format_int(country_row.get('requests'))}")
            lines.append(f"HTTP bytes: {format_bytes(country_row.get('bytes'))}")
    title = country_label(key) if kind == "country" and key else (key or kind.title())
    return {"title": title, "lines": lines, "related": related[:12]}
