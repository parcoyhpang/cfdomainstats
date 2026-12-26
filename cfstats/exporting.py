"""CSV and JSON export helpers."""

from __future__ import annotations

import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Any

from .store import EXPORTS_DIR, ensure_dirs


def _stamp() -> str:
    return datetime.now().strftime("%Y%m%d-%H%M%S")


def export_json(name: str, payload: Any) -> Path:
    ensure_dirs()
    path = EXPORTS_DIR / f"{name}-{_stamp()}.json"
    path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return path


def export_csv(name: str, rows: list[dict[str, Any]]) -> Path:
    ensure_dirs()
    path = EXPORTS_DIR / f"{name}-{_stamp()}.csv"
    fieldnames = list(rows[0].keys()) if rows else ["empty"]
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames)
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
    return path
