"""Controlled local Radar import tests; every database lives under tmp_path."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from app.services.auth_store import AuthStore
from app.services.radar_store import RadarStore
from scripts import radar_import


FIXTURES = Path(__file__).parent / "fixtures" / "radar"
VALID_EVENT = FIXTURES / "valid_critical_illness.json"
DUPLICATE_EVENT = FIXTURES / "duplicate_external_id.json"
INVALID_EVENT = FIXTURES / "invalid_missing_required.json"


@pytest.fixture
def isolated_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(radar_import.settings, "app_env", "development")
    monkeypatch.setattr(radar_import.settings, "data_dir", tmp_path / "configured_data")


def test_mock_import_requires_explicit_flag(
    tmp_path: Path, isolated_settings: None, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "radar.sqlite3"

    result = radar_import.main([str(VALID_EVENT), "--db", str(db)])

    captured = capsys.readouterr()
    assert result == 1
    assert "imported=0 skipped=0 failed=1" in captured.out
    assert "--allow-test-data" in captured.err
    assert not db.exists()


def test_mock_import_is_blocked_in_production(
    tmp_path: Path,
    isolated_settings: None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    db = tmp_path / "radar.sqlite3"
    monkeypatch.setattr(radar_import.settings, "app_env", "production")

    result = radar_import.main(
        [str(VALID_EVENT), "--db", str(db), "--allow-test-data"]
    )

    captured = capsys.readouterr()
    assert result == 1
    assert "imported=0 skipped=0 failed=1" in captured.out
    assert "APP_ENV=development" in captured.err
    assert not db.exists()


def test_mock_import_cannot_target_configured_auth_database(
    tmp_path: Path, isolated_settings: None, capsys: pytest.CaptureFixture[str]
) -> None:
    db = radar_import.settings.data_dir / "auth.sqlite3"

    result = radar_import.main(
        [str(VALID_EVENT), "--db", str(db), "--allow-test-data"]
    )

    captured = capsys.readouterr()
    assert result == 1
    assert "imported=0 skipped=0 failed=1" in captured.out
    assert "DATA_DIR/auth.sqlite3" in captured.err
    assert not db.exists()


def test_mock_import_rejects_existing_database_with_user_data(
    tmp_path: Path, isolated_settings: None, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "other_user_database.sqlite3"
    RadarStore(db)
    AuthStore(db).create_mock_session()

    result = radar_import.main(
        [str(VALID_EVENT), "--db", str(db), "--allow-test-data"]
    )

    captured = capsys.readouterr()
    assert result == 1
    assert "existing --db contains user or policy data" in captured.err
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM radar_events").fetchone()[0] == 0


def test_duplicate_is_skipped_and_conflict_is_reported_without_overwrite(
    tmp_path: Path, isolated_settings: None, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "radar.sqlite3"
    command = ["--db", str(db), "--allow-test-data"]

    assert radar_import.main([str(VALID_EVENT), *command]) == 0
    assert "imported=1 skipped=0 failed=0" in capsys.readouterr().out

    assert radar_import.main([str(DUPLICATE_EVENT), *command]) == 0
    assert "imported=0 skipped=1 failed=0" in capsys.readouterr().out

    original = json.loads(VALID_EVENT.read_text(encoding="utf-8"))
    conflict = {**original, "content": "Changed content for conflict test"}
    conflict_file = tmp_path / "conflict.json"
    conflict_file.write_text(json.dumps(conflict, ensure_ascii=False), encoding="utf-8")

    assert radar_import.main([str(conflict_file), *command]) == 1
    captured = capsys.readouterr()
    assert "imported=0 skipped=0 failed=1" in captured.out
    assert "Conflicting external_id" in captured.err

    with sqlite3.connect(db) as connection:
        rows = connection.execute(
            "SELECT content FROM radar_events WHERE external_id = ?",
            (original["external_id"],),
        ).fetchall()
        sources = connection.execute("SELECT COUNT(*) FROM radar_event_sources").fetchone()[0]
    assert rows == [(original["content"],)]
    assert sources == 1


def test_invalid_schema_reports_field_without_creating_database(
    tmp_path: Path, isolated_settings: None, capsys: pytest.CaptureFixture[str]
) -> None:
    db = tmp_path / "radar.sqlite3"

    result = radar_import.main(
        [str(INVALID_EVENT), "--db", str(db), "--allow-test-data"]
    )

    captured = capsys.readouterr()
    assert result == 1
    assert "imported=0 skipped=0 failed=1" in captured.out
    assert "validation failed: title: Field required" in captured.err
    assert not db.exists()


@pytest.mark.parametrize("mock_first", [True, False])
def test_real_and_mock_events_cannot_share_import_database(
    tmp_path: Path,
    isolated_settings: None,
    capsys: pytest.CaptureFixture[str],
    mock_first: bool,
) -> None:
    mock = json.loads(VALID_EVENT.read_text(encoding="utf-8"))
    real = {
        **mock,
        "external_id": "real_notice_001",
        "event_type": "company_notice",
        "is_test_data": False,
        "sources": [{"name": "新闻来源", "url": "https://example.com/notice", "source_type": "news"}],
    }
    events = [mock, real] if mock_first else [real, mock]
    input_file = tmp_path / "mixed.json"
    input_file.write_text(json.dumps(events, ensure_ascii=False), encoding="utf-8")
    db = tmp_path / "mixed.sqlite3"

    result = radar_import.main(
        [str(input_file), "--db", str(db), "--allow-test-data"]
    )

    captured = capsys.readouterr()
    assert result == 1
    assert "imported=1 skipped=0 failed=1" in captured.out
    with sqlite3.connect(db) as connection:
        assert connection.execute("SELECT COUNT(*) FROM radar_events").fetchone()[0] == 1
        flag = connection.execute("SELECT is_test_data FROM radar_events").fetchone()[0]
    assert flag == int(mock_first)
