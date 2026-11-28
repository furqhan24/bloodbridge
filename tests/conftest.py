"""
conftest.py — pytest fixtures for BloodBridge tests.

Uses a temporary database so the real bloodbridge.db is never touched.
"""

import os
import sys
import tempfile
import pytest

# Ensure the project root is on sys.path
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)


@pytest.fixture(autouse=True)
def temp_db(tmp_path, monkeypatch):
    """Point every module at a fresh temporary database for the duration of the test."""
    db_file = str(tmp_path / "test_bloodbridge.db")

    # Patch database.DB_PATH before importing anything that calls get_connection()
    import database
    monkeypatch.setattr(database, "DB_PATH", db_file)

    # Also patch the sqlite3.connect call path used via get_connection in tools
    import tools
    # tools imports get_connection from database — the monkeypatch above covers it.

    # Initialise a fresh schema + seed data
    database.init_db()

    yield db_file
