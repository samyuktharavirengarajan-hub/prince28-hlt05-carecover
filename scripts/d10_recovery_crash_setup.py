import asyncio
from pathlib import Path

from d10_recovery_safety import assert_isolated_d10_environment
from sqlalchemy import select

from carecover.config import get_settings
from carecover.db.ingest_jobs import IngestRepository
from carecover.db.models import IngestItem
from carecover.db.session import make_engine, make_sessionmaker
from carecover.workers.queue import Queue


async def main():
    settings = get_settings()
    assert_isolated_d10_environment(settings)
    engine = make_engine(settings)
    sessionmaker = make_sessionmaker(engine)

    try:
        records = []

        for number in range(1, 21):
            path = Path(f"data/d10_recovery/crash_batch/doc_{number:02d}.txt")

            if not path.is_file() or path.stat().st_size == 0:
                raise RuntimeError(f"Missing or empty test file: {path}")

            records.append(
                {
                    "file_path": path.as_posix(),
                    "status": "downloaded",
                    "source": "d10_recovery_crash",
                    "title": f"D10 Crash Recovery Test {number:02d}",
                    "url": f"https://example.invalid/d10-crash/{number:02d}",
                    "licence": "Test data only",
                }
            )

        async with sessionmaker() as session:
            existing = await session.scalar(
                select(IngestItem.id)
                .where(IngestItem.record["source"].as_string() == "d10_recovery_crash")
                .limit(1)
            )

            if existing:
                raise RuntimeError("Crash batch already exists; refusing duplicate setup.")

            job_id, item_ids = await IngestRepository(session).create(records)

        queue = await Queue.connect(settings.redis_url)
        try:
            added = await queue.put(item_ids)
        finally:
            await queue.close()

        print(f"Crash recovery job ID: {job_id}")
        print(f"Database items created: {len(item_ids)}")
        print(f"Redis jobs added: {added}")

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
