from types import SimpleNamespace
from unittest.mock import AsyncMock, call

import pytest

from carecover.workers.queue import JOB, Queue


@pytest.mark.asyncio
async def test_startup_recovers_queued_and_running_items(monkeypatch):
    engine = object()
    redis = object()
    gateway = object()
    recorder = object()
    pace = object()
    session = AsyncMock()
    session.__aenter__.return_value = session

    repository = SimpleNamespace(open_item_ids=AsyncMock(return_value=[12, 18, 25]))

    class FakeQueue:
        def __init__(self, pool):
            assert pool is redis

        async def put(self, item_ids):
            assert item_ids == [12, 18, 25]
            return len(item_ids)

    monkeypatch.setenv("APP_ENV", "ci")
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://localhost:5433/app_test",
    )

    from carecover.workers import main as worker_main

    monkeypatch.setattr(worker_main, "make_engine", lambda settings: engine)
    monkeypatch.setattr(
        worker_main,
        "make_sessionmaker",
        lambda value: lambda: session,
    )
    monkeypatch.setattr(
        worker_main,
        "IngestRepository",
        lambda value: repository,
    )
    monkeypatch.setattr(worker_main, "Queue", FakeQueue)
    monkeypatch.setattr(
        worker_main,
        "build_gateway",
        lambda settings, recorder_fn: gateway,
    )
    monkeypatch.setattr(
        worker_main,
        "make_recorder",
        lambda sessionmaker: recorder,
    )
    monkeypatch.setattr(
        worker_main,
        "Pace",
        lambda rpm: pace,
    )

    def no_prompt(*args):
        raise FileNotFoundError("No extraction prompt")

    monkeypatch.setattr(worker_main, "latest", no_prompt)

    settings = SimpleNamespace(
        log_level="INFO",
        ingest_rpm=12,
        prompts_dir="prompts",
    )

    ctx = {
        "settings": settings,
        "redis": redis,
        "embedded": True,
    }

    await worker_main.startup(ctx)

    repository.open_item_ids.assert_awaited_once()
    assert ctx["engine"] is engine
    assert ctx["sessionmaker"] is not None
    assert ctx["gateway"] is gateway
    assert ctx["pace"] is pace


@pytest.mark.asyncio
async def test_queue_uses_stable_job_ids_and_counts_new_jobs():
    pool = SimpleNamespace(enqueue_job=AsyncMock(side_effect=[object(), None, object()]))

    queue = Queue(pool)

    added = await queue.put([12, 18, 25])

    assert added == 2
    assert pool.enqueue_job.await_args_list == [
        call(JOB, 12, _job_id="ingest:12"),
        call(JOB, 18, _job_id="ingest:18"),
        call(JOB, 25, _job_id="ingest:25"),
    ]
