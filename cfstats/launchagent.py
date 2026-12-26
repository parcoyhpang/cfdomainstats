"""Install, inspect, or remove the background sync LaunchAgent.

The agent runs ``python -m cfstats sync`` on an interval. ``install`` is
idempotent: if the plist on disk already matches and the job is loaded, it
does nothing. This matters because ``launchctl bootout`` stops a running job,
so it must never be called from inside the sync the agent itself started.
"""

from __future__ import annotations

import os
import plistlib
import subprocess
import sys
from pathlib import Path
from typing import Any

from .store import LAUNCH_AGENT_LABEL, LAUNCH_AGENT_PATH, LOG_DIR, load_settings

ROOT = Path(__file__).resolve().parent.parent


def _python() -> str:
    venv = ROOT / ".venv" / "bin" / "python"
    if venv.exists():
        return str(venv)
    return sys.executable


def _domain() -> str:
    return f"gui/{os.getuid()}"


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["launchctl", *args], capture_output=True, text=True, check=False)


def build_payload(minutes: int) -> dict[str, Any]:
    return {
        "Label": LAUNCH_AGENT_LABEL,
        "ProgramArguments": [_python(), "-m", "cfstats", "sync"],
        "WorkingDirectory": str(ROOT),
        "StartInterval": max(15, int(minutes)) * 60,
        "RunAtLoad": True,
        "ProcessType": "Background",
        "LowPriorityIO": True,
        "StandardOutPath": str(LOG_DIR / "sync.log"),
        "StandardErrorPath": str(LOG_DIR / "sync.err"),
        "EnvironmentVariables": {"PYTHONPATH": str(ROOT)},
    }


def is_loaded() -> bool:
    return _launchctl("print", f"{_domain()}/{LAUNCH_AGENT_LABEL}").returncode == 0


def _current_payload() -> dict[str, Any] | None:
    try:
        return plistlib.loads(LAUNCH_AGENT_PATH.read_bytes())
    except (OSError, plistlib.InvalidFileException):
        return None


def install(minutes: int | None = None) -> Path:
    if minutes is None:
        minutes = int(load_settings().get("refresh_minutes") or 60)
    payload = build_payload(minutes)
    LOG_DIR.mkdir(parents=True, exist_ok=True)
    loaded = is_loaded()
    if loaded and _current_payload() == payload:
        return LAUNCH_AGENT_PATH
    LAUNCH_AGENT_PATH.parent.mkdir(parents=True, exist_ok=True)
    LAUNCH_AGENT_PATH.write_bytes(plistlib.dumps(payload))
    if loaded:
        _launchctl("bootout", f"{_domain()}/{LAUNCH_AGENT_LABEL}")
    result = _launchctl("bootstrap", _domain(), str(LAUNCH_AGENT_PATH))
    _launchctl("enable", f"{_domain()}/{LAUNCH_AGENT_LABEL}")
    if result.returncode != 0 and not is_loaded():
        raise RuntimeError(f"launchctl bootstrap failed: {result.stderr.strip() or result.returncode}")
    return LAUNCH_AGENT_PATH


def uninstall() -> None:
    if is_loaded():
        _launchctl("bootout", f"{_domain()}/{LAUNCH_AGENT_LABEL}")
    if LAUNCH_AGENT_PATH.exists():
        LAUNCH_AGENT_PATH.unlink()


def status() -> dict[str, Any]:
    payload = _current_payload() or {}
    return {
        "label": LAUNCH_AGENT_LABEL,
        "plist": str(LAUNCH_AGENT_PATH),
        "installed": LAUNCH_AGENT_PATH.exists(),
        "loaded": is_loaded(),
        "interval_minutes": int(payload.get("StartInterval", 0)) // 60 or None,
        "program": payload.get("ProgramArguments"),
    }


def apply_from_settings() -> None:
    """Call only when the user changes settings, never from the sync itself."""
    settings = load_settings()
    if settings.get("launch_agent_enabled"):
        install(int(settings.get("refresh_minutes") or 60))
    else:
        uninstall()
