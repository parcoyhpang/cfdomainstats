import importlib
import sys

import pytest


@pytest.fixture()
def home(tmp_path, monkeypatch):
    """Isolate all app data under a temp CFSTATS_HOME and reload modules."""
    monkeypatch.setenv("CFSTATS_HOME", str(tmp_path / "support"))
    for name in [m for m in sys.modules if m.startswith("cfstats")]:
        del sys.modules[name]
    import cfstats.store as store

    importlib.reload(store)
    yield tmp_path
    for name in [m for m in sys.modules if m.startswith("cfstats")]:
        del sys.modules[name]
