import asyncio
import os

from arq.worker import Worker
from d10_recovery_safety import assert_isolated_d10_environment

from carecover.config import get_settings
from carecover.workers import ingest
from carecover.workers.main import worker_options

original_process = ingest.process


async def delayed_process(ctx, session, item):
    print(
        f"TEST DELAY: item {item.id} is processing",
        flush=True,
    )
    await asyncio.sleep(30)
    return await original_process(ctx, session, item)


async def main():
    settings = get_settings()
    assert_isolated_d10_environment(settings)

    ingest.process = delayed_process

    worker = Worker(
        **worker_options(settings),
        handle_signals=False,
    )

    print(f"TEST WORKER PID: {os.getpid()}", flush=True)

    try:
        await worker.async_run()
    finally:
        await worker.close()


if __name__ == "__main__":
    asyncio.run(main())
