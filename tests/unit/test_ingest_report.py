from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from scripts.ingest_report import (
    _count_item_statuses,
    _elapsed_seconds,
    _format_percentiles,
)


def test_count_item_statuses_and_pages():
    items = [
        SimpleNamespace(status="done", pages=10),
        SimpleNamespace(status="failed", pages=5),
        SimpleNamespace(status="queued", pages=None),
        SimpleNamespace(status="unexpected", pages=2),
    ]

    counts, pages, unrecognized = _count_item_statuses(items)

    assert counts == {
        "queued": 1,
        "running": 0,
        "done": 1,
        "skipped": 0,
        "failed": 1,
    }
    assert pages == 17
    assert unrecognized == 1


def test_elapsed_seconds_uses_latest_update():
    created_at = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    items = [
        SimpleNamespace(updated_at=created_at + timedelta(seconds=30)),
        SimpleNamespace(updated_at=created_at + timedelta(seconds=90)),
        SimpleNamespace(updated_at=None),
    ]

    assert _elapsed_seconds(items, created_at) == 90


def test_elapsed_seconds_returns_zero_when_updates_are_missing():
    created_at = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    items = [
        SimpleNamespace(updated_at=None),
        SimpleNamespace(updated_at=None),
    ]

    assert _elapsed_seconds(items, created_at) == 0


def test_elapsed_seconds_clamps_negative_duration():
    created_at = datetime(2026, 12, 1, 10, 0, tzinfo=UTC)
    items = [SimpleNamespace(updated_at=created_at - timedelta(seconds=30))]

    assert _elapsed_seconds(items, created_at) == 0


def test_format_percentiles_preserves_values_and_marks_missing():
    stats = {
        "minimum": 10,
        "median": 25,
        "p90": None,
        "maximum": 40,
    }

    assert _format_percentiles(stats) == {
        "minimum": 10,
        "median": 25,
        "p90": "N/A",
        "maximum": 40,
    }


def test_format_percentiles_handles_empty_statistics():
    stats = {
        "minimum": None,
        "median": None,
        "p90": None,
        "maximum": None,
    }

    assert _format_percentiles(stats) == {
        "minimum": "N/A",
        "median": "N/A",
        "p90": "N/A",
        "maximum": "N/A",
    }
