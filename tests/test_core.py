import multiprocessing
import plistlib

import pytest


def test_store_uses_cfstats_home(home):
    from cfstats import store

    store.ensure_dirs()
    assert store.APP_SUPPORT == home / "support"
    assert store.BRIEFING_DIR.is_dir()
    assert store.load_settings()["timezone"] == "local"


def test_settings_round_trip_and_clamps(home):
    from cfstats import store

    settings = store.load_settings()
    settings["refresh_minutes"] = 1
    store.save_settings(settings)
    assert store.load_settings()["refresh_minutes"] == 15


def _hold_lock(path, ready, release):
    import fcntl

    with open(path, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        ready.set()
        release.wait(10)


def test_sync_lock_rejects_second_process(home):
    from cfstats import store, sync

    store.ensure_dirs()
    ctx = multiprocessing.get_context("spawn")
    ready, release = ctx.Event(), ctx.Event()
    proc = ctx.Process(target=_hold_lock, args=(str(store.LOCK_PATH), ready, release))
    proc.start()
    try:
        assert ready.wait(10)
        with pytest.raises(sync.SyncBusyError):
            with sync.sync_lock():
                pass
    finally:
        release.set()
        proc.join(10)
    with sync.sync_lock():
        pass


def test_user_agent_privacy(home):
    from cfstats import sync

    ua = "Mozilla/5.0 (Macintosh) Safari/605"
    assert sync._user_agent(ua, keep_full=False) == ""
    assert sync._user_agent("sqlmap/1.7", keep_full=False) == "sqlmap"
    assert sync._user_agent(ua, keep_full=True) == ua


class FakeClient:
    def __init__(self, accounts):
        self.accounts = accounts

    def verify_token(self):
        return {"status": "active"}

    def list_accounts(self):
        return self.accounts

    def list_zones(self, account_id=""):
        return [{"id": "z1", "name": "example.com", "account_id": "acct-1", "account_name": "Acme", "plan": "Free", "status": "active"}]


def test_discover_falls_back_to_zone_account(home):
    from cfstats import db, store, sync

    db.init_db()
    zones, settings = sync.discover(FakeClient([]), store.load_settings())
    assert settings["account_id"] == "acct-1"
    assert settings["account_name"] == "Acme"
    assert settings["selected_zone_ids"] == ["z1"]


def test_db_rejects_unknown_table(home):
    from cfstats import db

    db.init_db()
    with pytest.raises(ValueError):
        db.insert_rows("meta; DROP TABLE zones", [{"a": 1}])


def test_launchagent_install_is_idempotent(home, monkeypatch):
    from cfstats import launchagent

    calls = []
    loaded = {"value": False}

    class Result:
        def __init__(self, code=0):
            self.returncode, self.stderr = code, ""

    def fake(*args):
        calls.append(args[0])
        if args[0] == "print":
            return Result(0 if loaded["value"] else 113)
        if args[0] == "bootstrap":
            loaded["value"] = True
        return Result()

    plist = home / "agent.plist"
    monkeypatch.setattr(launchagent, "_launchctl", fake)
    monkeypatch.setattr(launchagent, "LAUNCH_AGENT_PATH", plist)
    monkeypatch.setattr(launchagent, "LOG_DIR", home / "logs")

    launchagent.install(60)
    assert "bootstrap" in calls and "bootout" not in calls
    assert plistlib.loads(plist.read_bytes())["StartInterval"] == 3600

    calls.clear()
    launchagent.install(60)
    assert "bootout" not in calls and "bootstrap" not in calls

    launchagent.install(30)
    assert calls.count("bootout") == 1 and calls.count("bootstrap") == 1


def test_cli_sync_never_touches_launchagent():
    import inspect

    from cfstats import cli

    assert "apply_from_settings" not in inspect.getsource(cli)


def test_notification_text_is_passed_as_arguments(monkeypatch):
    from cfstats import notifications

    seen = {}
    monkeypatch.setattr(notifications.subprocess, "run", lambda argv, **kw: seen.setdefault("argv", argv))
    notifications.notify('Title "x"', 'Broke \\ here\n"quoted"')
    argv = seen["argv"]
    assert argv[-2] == 'Title "x"'
    assert "\n" not in argv[-1]
    assert all("Broke" not in part for part in argv[:-2])


def test_merge_rows_sums_duplicate_keys(home):
    from cfstats import sync

    rows = [
        {"zone_id": "z", "hostname": "", "range_key": "7d", "path": "/", "pageviews": 2, "visits": 1},
        {"zone_id": "z", "hostname": "", "range_key": "7d", "path": "/", "pageviews": 3, "visits": 2},
        {"zone_id": "z", "hostname": "", "range_key": "7d", "path": "/a", "pageviews": 1, "visits": 1},
    ]
    out = sync._merge_rows(rows, ("zone_id", "hostname", "range_key", "path"), ("pageviews", "visits"))
    assert len(out) == 2
    assert next(r for r in out if r["path"] == "/")["pageviews"] == 5


def test_rum_batch_sends_one_request_with_aliases(home):
    from datetime import datetime, timedelta, timezone

    from cfstats import sync

    sent = []

    class Client:
        def graphql(self, query, variables):
            sent.append((query, variables))
            return {"viewer": {"accounts": [{"pages": [{"count": 3}], "country": [{"count": 1}]}]}}

    end = datetime(2026, 1, 2, tzinfo=timezone.utc)
    out = sync._rum_batch(Client(), "acct", end - timedelta(days=1), end, "example.com",
                          {"pages": (["requestPath"], 100), "country": (["countryName"], 80)})
    assert len(sent) == 1
    query, variables = sent[0]
    assert "pages: rumPageloadEventsAdaptiveGroups" in query and "country: rumPageloadEventsAdaptiveGroups" in query
    assert variables["host"] == "example.com"
    assert out["pages"][0]["count"] == 3 and out["country"][0]["count"] == 1


def test_country_names_prefer_main_shape():
    from cfstats.geo import country_name

    assert country_name("AU") == "Australia"


def test_demo_refuses_default_home(monkeypatch):
    import importlib
    import sys

    monkeypatch.delenv("CFSTATS_HOME", raising=False)
    for name in [m for m in sys.modules if m.startswith("cfstats")]:
        del sys.modules[name]
    demo = importlib.import_module("cfstats.demo")
    with pytest.raises(SystemExit):
        demo.generate()


def test_demo_generates_data(home):
    from cfstats import db, demo

    out = demo.generate()
    assert out["zone"] == "brightbean.coffee"
    with db.connect() as conn:
        assert conn.execute("SELECT COUNT(*) FROM http_timeseries").fetchone()[0] > 1000
        assert conn.execute("SELECT COUNT(*) FROM web_vitals").fetchone()[0] > 0


def test_demo_mode_hides_token(monkeypatch):
    from cfstats import keychain

    monkeypatch.setenv("CFSTATS_DEMO", "1")
    assert keychain.get_api_token() == ""
