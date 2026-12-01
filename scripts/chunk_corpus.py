"""Generate and persist chunks for parsed corpus documents."""

from __future__ import annotations

import argparse
import asyncio
from time import perf_counter

from carecover.config import get_settings
from carecover.db.chunks import ChunkRepository
from carecover.db.session import make_engine, make_sessionmaker
from carecover.ingest.chunk import chunk_pages


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate document chunks and store them in PostgreSQL."
    )
    parser.add_argument(
        "--strategy",
        choices=("structure", "fixed"),
        default="structure",
        help="Chunking strategy (default: structure).",
    )
    parser.add_argument(
        "--tokens",
        type=int,
        default=400,
        help="Maximum target tokens per chunk (default: 400).",
    )
    parser.add_argument(
        "--overlap",
        type=int,
        default=60,
        help="Token overlap for fixed chunks (default: 60).",
    )
    parser.add_argument(
        "--rebuild",
        action="store_true",
        help="Regenerate chunks even when they already exist.",
    )
    return parser.parse_args()


async def main(args: argparse.Namespace) -> None:
    if args.tokens < 1:
        raise SystemExit("--tokens must be at least 1")

    if args.strategy == "fixed" and (args.overlap < 0 or args.overlap >= args.tokens):
        raise SystemExit("--overlap must be non-negative and smaller than --tokens")

    engine = make_engine(get_settings())
    started = perf_counter()

    processed = 0
    created = 0
    skipped = 0
    failures = 0

    try:
        async with make_sessionmaker(engine)() as session:
            repository = ChunkRepository(session)

            documents = await repository.todo(
                args.strategy,
                rebuild=args.rebuild,
            )

            print(f"Found {len(documents)} documents for strategy={args.strategy!r}")

            for document in documents:
                try:
                    pages = await repository.pages(document.id)

                    if not pages:
                        print(f"SKIP document={document.id}: no parsed pages")
                        skipped += 1
                        continue

                    pieces = chunk_pages(
                        pages,
                        strategy=args.strategy,
                        max_tokens=args.tokens,
                        overlap=args.overlap,
                    )

                    count = await repository.replace(
                        document,
                        args.strategy,
                        pieces,
                    )
                    await session.commit()

                    processed += 1
                    created += count

                    print(f"OK document={document.id} pages={len(pages)} chunks={count}")

                except Exception as exc:
                    await session.rollback()
                    failures += 1
                    print(f"ERROR document={document.id}: {type(exc).__name__}: {exc}")

    finally:
        await engine.dispose()

    elapsed = perf_counter() - started

    print("\nChunking summary")
    print("----------------")
    print(f"Strategy:   {args.strategy}")
    print(f"Processed:  {processed}")
    print(f"Chunks:     {created}")
    print(f"Skipped:    {skipped}")
    print(f"Failures:   {failures}")
    print(f"Duration:   {elapsed:.2f}s")


if __name__ == "__main__":
    asyncio.run(main(parse_args()))
