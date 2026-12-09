"""Shared pytest fixtures for the shopping-tracker test suite.

Pattern per the repo standards: every test runs against a fresh temporary
SQLite file — never the live data/database.db. DATABASE (and CONFIG_PATH) are
patched BEFORE init_db() runs, then a Flask test client is returned.
"""

import sys
from pathlib import Path

import pytest

# Make the app module importable when pytest is invoked from the repo root.
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import app as app_module

# Mirrors data/config.yaml (never read by tests — this copy lives in tmp_path).
TEST_CONFIG = """\
purchasers:
  - name: Ben
    card_last4: '0153'
  - name: Ben
    card_last4: '4350'
  - name: Andy
    card_last4: '8197'
"""


@pytest.fixture
def app_paths(tmp_path, monkeypatch):
    """Point the app at a temp DB/config/log so tests never touch data/."""
    config = tmp_path / "config.yaml"
    config.write_text(TEST_CONFIG, encoding="utf-8")
    monkeypatch.setattr(app_module, "DATABASE", str(tmp_path / "test.db"))
    monkeypatch.setattr(app_module, "CONFIG_PATH", str(config))
    monkeypatch.setattr(app_module, "LOG_PATH", str(tmp_path / "log.txt"))
    return tmp_path


@pytest.fixture
def client(app_paths):
    """Flask test client against a fresh temp DB and temp purchaser config.

    Tests may rewrite the config file (tmp_path / "config.yaml") at any point;
    get_participants() reads it fresh on every call.
    """
    app_module.init_db()
    return app_module.app.test_client()


@pytest.fixture
def golden_lines():
    fixture = Path(__file__).parent / "fixtures" / "aldi_receipt.txt"
    return fixture.read_text(encoding="utf-8").splitlines()
