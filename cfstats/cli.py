"""Command-line entry for the GUI and headless sync."""

from __future__ import annotations

import argparse
import json
import sys

from . import db
from .briefing import write_briefing, write_schema
from .cloudflare import CloudflareClient, CloudflareError
from .keychain import get_api_token
from .launchagent import install, status, uninstall
from .store import briefing_paths, load_settings
from .sync import SyncBusyError, discover, sync_all


def _print(payload) -> None:
    if isinstance(payload, (dict, list)):
        print(json.dumps(payload, indent=2))
    else:
        print(payload)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="cfstats", description="CF Domain Stats")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("app", help="Open the Mac app")
    sub.add_parser("sync", help="Refresh Cloudflare stats into SQLite and briefing JSON")
    sub.add_parser("briefing", help="Rewrite briefing/briefing.json from the local database")
    sub.add_parser("paths", help="Print local data paths for an AI routine")
    sub.add_parser("verify", help="Verify the Keychain API token and list zones")
    sub.add_parser("install-agent", help="Install the background LaunchAgent")
    sub.add_parser("uninstall-agent", help="Remove the background LaunchAgent")
    sub.add_parser("agent-status", help="Show whether the background LaunchAgent is loaded")
    sub.add_parser("version", help="Print the version")
    demo = sub.add_parser("demo", help="Fill CFSTATS_HOME with synthetic demo data (never touches real data)")
    demo.add_argument("--open", action="store_true", help="Open the app on the demo data afterwards")
    args = parser.parse_args(argv)

    command = args.command or "app"
    if command == "app":
        from .app import main as app_main

        app_main()
        return 0
    if command == "paths":
        write_schema()
        _print(briefing_paths())
        return 0
    if command == "briefing":
        db.init_db()
        _print(write_briefing(load_settings()))
        return 0
    if command == "install-agent":
        print(install())
        return 0
    if command == "version":
        from . import __version__

        print(__version__)
        return 0
    if command == "demo":
        from .demo import generate

        _print(generate())
        if args.open:
            from .app import main as app_main

            app_main()
        return 0
    if command == "agent-status":
        _print(status())
        return 0
    if command == "uninstall-agent":
        uninstall()
        print("LaunchAgent removed.")
        return 0
    if command == "verify":
        token = get_api_token()
        if not token:
            print("No API token in Keychain.", file=sys.stderr)
            return 1
        try:
            client = CloudflareClient(token)
            info = client.verify_token()
            zones, settings = discover(client, load_settings())
        except CloudflareError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        _print({"token": info, "account": settings.get("account_name"), "zones": zones})
        return 0
    if command == "sync":
        try:
            result = sync_all(progress=lambda message: print(message, file=sys.stderr))
        except SyncBusyError as exc:
            print(str(exc), file=sys.stderr)
            return 75  # EX_TEMPFAIL: another sync holds the lock
        except Exception as exc:  # noqa: BLE001
            print(str(exc), file=sys.stderr)
            return 1
        # Never touch the LaunchAgent here: this may be the agent's own run.
        _print(result)
        return 0 if result.get("status") in {"ok", "partial"} else 1
    parser.print_help()
    return 1
