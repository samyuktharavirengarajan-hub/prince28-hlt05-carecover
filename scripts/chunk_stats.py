"""Report chunk statistics and reproducible quality samples."""

from __future__ import annotations

import argparse
import asyncio
import csv
from pathlib import Path

from carecover.config import get_settings
from carecover.db.chunks import ChunkRepository
from carecover.db.session import make_engine, make_sessionmaker


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Measure chunk quality and inspect sample chunks.")
    parser.add_argument(
        "--strategy",
        choices=("structure", "fixed"),
        default="structure",
        help="Chunking strategy (default: structure).",
    )
    parser.add_argument(
        "--spot",
        type=int,
        default=5,
        help="Number of leaf chunks to inspect (default: 5).",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=3,
        help="Random sample seed (default: 3).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=400,
        help="Target token limit used for the over-limit metric.",
    )
    parser.add_argument(
        "--histogram-csv",
        type=Path,
        help="Optional path to export leaf token histogram as CSV.",
    )
    return parser.parse_args()


async def main(args: argparse.Namespace) -> None:
    if args.spot < 0:
        raise SystemExit("--spot must be non-negative")
    if args.limit < 1:
        raise SystemExit("--limit must be at least 1")

    engine = make_engine(get_settings())

    try:
        async with make_sessionmaker(engine)() as session:
            repository = ChunkRepository(session)

            stats = await repository.stats(
                args.strategy,
                limit_tokens=args.limit,
            )

            print(f"\nChunk statistics: {args.strategy}")
            print("=" * 60)
            for label, key in (
                ("Documents", "documents"),
                ("Total chunks", "chunks"),
                ("Leaf chunks", "leaf_chunks"),
                ("Parent chunks", "parents"),
                ("Total leaf tokens", "tokens"),
                ("Minimum tokens", "minimum"),
                ("P10 tokens", "p10"),
                ("Median tokens", "median"),
                ("P90 tokens", "p90"),
                ("Maximum tokens", "maximum"),
                ("Average tokens", "average"),
                ("Tiny chunks (<40)", "tiny"),
                (f"Over limit (> {args.limit})", "over_limit"),
                ("Duplicate hash groups", "duplicate_hash_groups"),
            ):
                print(f"{label:28} {stats[key]}")

            print(f"{'Chunk kinds':28} {stats['kinds']}")
            print("\nLeaf chunk token histogram")
            print("-" * 60)

            max_count = max(
                (bucket["count"] for bucket in stats["histogram"]),
                default=0,
            )

            for bucket in stats["histogram"]:
                count = bucket["count"]
                bar_length = round(count / max_count * 30) if max_count else 0
                bar = "#" * bar_length
                print(f"{bucket['range']:12} {count:6} {bar}")

            if args.histogram_csv:
                args.histogram_csv.parent.mkdir(parents=True, exist_ok=True)

                with args.histogram_csv.open(
                    "w",
                    newline="",
                    encoding="utf-8",
                ) as csv_file:
                    writer = csv.DictWriter(
                        csv_file,
                        fieldnames=("range", "count"),
                    )
                    writer.writeheader()
                    writer.writerows(stats["histogram"])

                print(f"\nHistogram CSV saved: {args.histogram_csv}")

            samples = await repository.sample(
                args.strategy,
                count=args.spot,
                seed=args.seed,
            )

            print(f"\nSpot-check: {len(samples)} leaf chunks (seed={args.seed})")
            print("=" * 60)

            for chunk in samples:
                headings = " > ".join(chunk.headings or [])
                print(
                    f"\nDocument: {chunk.document_id} | "
                    f"Chunk: {chunk.id} | "
                    f"Ordinal: {chunk.ordinal}"
                )
                print(
                    f"Pages: {chunk.page_no}-{chunk.page_end} | "
                    f"Kind: {chunk.kind} | "
                    f"Tokens: {chunk.tokens}"
                )
                print(f"Headings: {headings or '(none)'}")
                print("-" * 60)
                print(chunk.text)

            if not samples:
                print("No leaf chunks found for this strategy.")

    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main(parse_args()))
