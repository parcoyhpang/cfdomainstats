"""Local anomaly detection over stored Cloudflare stats."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from . import db
from .formatters import cwv_rating, iso_utc, range_bounds, utc_now


def _avg(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def detect_anomalies(settings: dict[str, Any]) -> list[dict[str, Any]]:
    now = utc_now()
    detected = iso_utc(now)
    rows: list[dict[str, Any]] = []
    zones = db.list_zones()
    selected = set(settings.get("selected_zone_ids") or [])
    for zone in zones:
        if selected and zone["id"] not in selected:
            continue
        zone_id = zone["id"]
        start = now - timedelta(days=8)
        series = db.http_series(zone_id, "", start, now, "day")
        if len(series) >= 4:
            latest = float(series[-1].get("requests") or 0)
            baseline = _avg([float(item.get("requests") or 0) for item in series[:-1]])
            if baseline >= 20:
                if latest >= baseline * 1.8:
                    rows.append(
                        {
                            "detected_at": detected,
                            "zone_id": zone_id,
                            "hostname": "",
                            "kind": "traffic_spike",
                            "severity": "high" if latest >= baseline * 2.5 else "medium",
                            "title": f"{zone['name']} traffic spiked",
                            "detail": f"Latest daily requests {latest:.0f} vs baseline {baseline:.0f}.",
                            "metric_value": latest,
                            "baseline": baseline,
                        }
                    )
                elif latest <= baseline * 0.45:
                    rows.append(
                        {
                            "detected_at": detected,
                            "zone_id": zone_id,
                            "hostname": "",
                            "kind": "traffic_drop",
                            "severity": "high",
                            "title": f"{zone['name']} traffic dropped",
                            "detail": f"Latest daily requests {latest:.0f} vs baseline {baseline:.0f}.",
                            "metric_value": latest,
                            "baseline": baseline,
                        }
                    )
            errors = float(series[-1].get("status_5xx") or 0)
            req = float(series[-1].get("requests") or 0)
            if req >= 20 and errors / req >= 0.05:
                rows.append(
                    {
                        "detected_at": detected,
                        "zone_id": zone_id,
                        "hostname": "",
                        "kind": "error_spike",
                        "severity": "high",
                        "title": f"{zone['name']} 5xx rate is elevated",
                        "detail": f"{errors:.0f} sampled 5xx responses out of {req:.0f} requests.",
                        "metric_value": errors / req,
                        "baseline": 0.05,
                    }
                )
        vitals = db.web_vitals_rows(zone_id, "", "7d")
        site = next((item for item in vitals if item.get("path") in ("/", "")), vitals[0] if vitals else None)
        if site:
            for metric, field in (("lcp", "lcp_p75"), ("inp", "inp_p75"), ("cls", "cls_p75")):
                rating = cwv_rating(metric, site.get(field))
                if rating == "poor":
                    rows.append(
                        {
                            "detected_at": detected,
                            "zone_id": zone_id,
                            "hostname": "",
                            "kind": "cwv_regression",
                            "severity": "medium",
                            "title": f"{zone['name']} {metric.upper()} is poor",
                            "detail": f"P75 {metric.upper()} is in the poor range for the last 7 days.",
                            "metric_value": float(site.get(field) or 0),
                            "baseline": 0,
                        }
                    )
        start7, end7 = range_bounds("7d")
        rum = db.sum_rum(zone_id, "", start7, end7)
        http = db.sum_http(zone_id, "", start7, end7)
        if http.get("requests", 0) > 50 and rum.get("pageviews", 0) == 0:
            rows.append(
                {
                    "detected_at": detected,
                    "zone_id": zone_id,
                    "hostname": "",
                    "kind": "rum_missing",
                    "severity": "low",
                    "title": f"{zone['name']} has HTTP traffic but no RUM pageviews",
                    "detail": "Enable Cloudflare Web Analytics or the JS beacon if you want page-level visitor stats.",
                    "metric_value": 0,
                    "baseline": http.get("requests", 0),
                }
            )
    return rows
