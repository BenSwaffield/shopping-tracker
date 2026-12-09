"""Shared pytest fixtures for the shopping-tracker test suite.

Pattern per the repo standards: every test runs against a fresh temporary
SQLite file — never the live data/database.db. DATABASE (and CONFIG_PATH) are
patched BEFORE init_db() runs, then a Flask test client is yielded.
"""

import sys
from pathlib import Path

import pytest

# Make the app module importable when pytest is invoked from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as app_module


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """Flask test client against a fresh temp DB and temp purchaser config.

    Tests may rewrite the config file (tmp_path / "config.yaml") at any point;
    get_participants() reads it fresh on every call.
    """
    database = tmp_path / "test.db"
    config = tmp_path / "config.yaml"
    config.write_text(
        "purchasers:\n"
        "  - name: Ben\n"
        "    card_last4: '0153'\n"
        "  - name: Andy\n"
        "    card_last4: '8197'\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(app_module, "DATABASE", str(database))
    monkeypatch.setattr(app_module, "CONFIG_PATH", str(config))
    app_module.init_db()
    yield app_module.app.test_client()
