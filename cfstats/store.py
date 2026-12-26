"""Local settings, paths, and saved views."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

APP_NAME = "CF Domain Stats"
APP_ID = os.environ.get("CFSTATS_APP_ID", "io.github.cfdomainstats")
APP_SUPPORT = Path(
    os.environ.get("CFSTATS_HOME")
    or Path.home() / "Library" / "Application Support" / "CFDomainStats"
).expanduser()
LOG_DIR = Path.home() / "Library" / "Logs" / "CFDomainStats"
SETTINGS_PATH = APP_SUPPORT / "settings.json"
DB_PATH = APP_SUPPORT / "stats.sqlite"
BRIEFING_DIR = APP_SUPPORT / "briefing"
BRIEFING_PATH = BRIEFING_DIR / "briefing.json"
SCHEMA_PATH = BRIEFING_DIR / "SCHEMA.md"
ANALYSIS_PATH = BRIEFING_DIR / "latest-analysis.json"
EXPORTS_DIR = APP_SUPPORT / "exports"
LOCK_PATH = APP_SUPPORT / "sync.lock"
LAUNCH_AGENT_LABEL = f"{APP_ID}.sync"
LAUNCH_AGENT_PATH = Path.home() / "Library" / "LaunchAgents" / f"{LAUNCH_AGENT_LABEL}.plist"

DEFAULTS: dict[str, Any] = {
    "account_id": "",
    "account_name": "",
    "selected_zone_ids": [],
    "selected_zone_id": "",
    "selected_host": "",
    "path_prefix": "",
    "range_key": "7d",
    "custom_start": "",
    "custom_end": "",
    "refresh_minutes": 60,
    "launch_agent_enabled": True,
    "store_client_ips": False,
    "notify_sync_failure": True,
    "notify_anomalies": True,
    "saved_views": [],
    "workers_enabled": False,
    "window_content_size": {},
    "timezone": "local",
    "table_heights": {},
}


def ensure_dirs() -> None:
    APP_SUPPORT.mkdir(parents=True, exist_ok=True)
    BRIEFING_DIR.mkdir(parents=True, exist_ok=True)
    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)


def load_settings() -> dict[str, Any]:
    ensure_dirs()
    data = dict(DEFAULTS)
    if SETTINGS_PATH.exists():
        try:
            stored = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                data.update(stored)
        except (OSError, json.JSONDecodeError):
            pass
    data["selected_zone_ids"] = [
        str(item).strip() for item in data.get("selected_zone_ids", []) if str(item).strip()
    ]
    data["saved_views"] = [
        item for item in data.get("saved_views", []) if isinstance(item, dict)
    ]
    data["refresh_minutes"] = max(15, int(data.get("refresh_minutes") or 60))
    data["range_key"] = str(data.get("range_key") or "7d")
    data["path_prefix"] = str(data.get("path_prefix") or "")
    data["selected_host"] = str(data.get("selected_host") or "")
    data["selected_zone_id"] = str(data.get("selected_zone_id") or "")
    data["store_client_ips"] = bool(data.get("store_client_ips"))
    data["launch_agent_enabled"] = bool(data.get("launch_agent_enabled", True))
    data["notify_sync_failure"] = bool(data.get("notify_sync_failure", True))
    data["notify_anomalies"] = bool(data.get("notify_anomalies", True))
    data["timezone"] = str(data.get("timezone") or "local")
    heights = data.get("table_heights")
    data["table_heights"] = heights if isinstance(heights, dict) else {}
    return data


def save_settings(settings: dict[str, Any]) -> None:
    ensure_dirs()
    SETTINGS_PATH.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def briefing_paths() -> dict[str, str]:
    ensure_dirs()
    return {
        "support": str(APP_SUPPORT),
        "sqlite": str(DB_PATH),
        "briefing": str(BRIEFING_PATH),
        "schema": str(SCHEMA_PATH),
        "analysis": str(ANALYSIS_PATH),
        "exports": str(EXPORTS_DIR),
    }

