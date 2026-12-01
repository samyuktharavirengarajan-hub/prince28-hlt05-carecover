"""Generate a reproducible ingestion report from the database."""

from __future__ import annotations

import asyncio
from pathlib import Path

from sqlalchemy import func, select

from carecover.config import get_settings
from carecover.db.chunks import ChunkRepository
from carecover.db.models import Document, IngestItem, IngestJob
from carecover.db.session import make_engine, make_sessionmaker


def _count_item_statuses(items):
    """Count recognized statuses, pages, and unrecognized statuses."""
    counts = {
        "queued": 0,
        "running": 0,
        "done": 0,
        "skipped": 0,
        "failed": 0,
    }
    pages = 0

    for item in items:
        if item.status in counts:
            counts[item.status] += 1
        pages += item.pages or 0

    unrecognized = len(items) - sum(counts.values())
    return counts, pages, unrecognized


def _elapsed_seconds(items, created_at):
    """Estimate elapsed time from job creation to the latest item update."""
    elapsed_values = [
        (item.updated_at - created_at).total_seconds()
        for item in items
        if item.updated_at is not None
    ]
    return max(max(elapsed_values, default=0), 0)


def _format_percentiles(chunk_stats):
    """Display missing percentile measurements as N/A."""
    return {
        name: chunk_stats[name] if chunk_stats[name] is not None else "N/A"
        for name in ("minimum", "median", "p90", "maximum")
    }


async def generate_report() -> None:
    settings = get_settings()
    engine = make_engine(settings)
    sessionmaker = make_sessionmaker(engine)

    try:
        async with sessionmaker() as session:
            jobs = list(
                (
                    await session.scalars(
                        select(IngestJob).order_by(IngestJob.created_at.desc()).limit(2)
                    )
                ).all()
            )

            totals = {
                "queued": 0,
                "running": 0,
                "done": 0,
                "skipped": 0,
                "failed": 0,
            }
            total_pages = 0
            total_minutes = 0.0
            total_requested = 0
            total_item_rows = 0
            mismatched_jobs = 0
            job_sections: list[str] = []

            for index, job in enumerate(jobs, start=1):
                items = list(
                    (
                        await session.scalars(select(IngestItem).where(IngestItem.job_id == job.id))
                    ).all()
                )

                counts, pages, unrecognized_statuses = _count_item_statuses(items)
                elapsed_seconds = _elapsed_seconds(items, job.created_at)

                elapsed_minutes = elapsed_seconds / 60
                total_minutes += elapsed_minutes
                total_pages += pages
                total_requested += job.requested
                total_item_rows += len(items)
                if len(items) != job.requested:
                    mismatched_jobs += 1

                for key in totals:
                    totals[key] += counts[key]

                job_sections.append(
                    "\n".join(
                        [
                            f"### Job {index}",
                            f"- Requested: {job.requested}",
                            f"- Actual item rows: {len(items)}",
                            f"- Item-count mismatch: {len(items) != job.requested}",
                            *[f"- {key.title()}: {value}" for key, value in counts.items()],
                            f"- Unrecognized statuses: {unrecognized_statuses}",
                            f"- Pages: {pages}",
                            f"- Estimated elapsed time (latest item update minus job creation): "
                            f"{elapsed_seconds:.1f} seconds ({elapsed_minutes:.2f} minutes)",
                        ]
                    )
                )

            document_count = await session.scalar(
                select(func.count(Document.id)).where(Document.doc_type != "record")
            )
            unique_count = await session.scalar(
                select(func.count(func.distinct(Document.external_id))).where(
                    Document.doc_type != "record"
                )
            )

            chunk_stats = await ChunkRepository(session).stats(
                settings.chunk_strategy,
                limit_tokens=settings.chunk_tokens,
            )
            percentile_labels = _format_percentiles(chunk_stats)

            failed_items = list(
                (
                    await session.scalars(
                        select(IngestItem)
                        .where(IngestItem.status == "failed")
                        .order_by(IngestItem.updated_at.desc())
                        .limit(50)
                    )
                ).all()
            )

            report = [
                "# CareCover - Ingestion Report",
                "<!-- generated:start -->",
                "## Configuration",
                f"- Ingestion concurrency: {settings.ingest_concurrency}",
                f"- Ingestion rate limit: {settings.ingest_rpm} requests per minute",
                f"- Chunk strategy: {settings.chunk_strategy}",
                f"- Chunk token limit: {settings.chunk_tokens}",
                f"## Latest {len(jobs)} ingestion job(s)",
                *(job_sections or ["No ingestion jobs found."]),
                f"## Combined results for the {len(jobs)} latest job(s)",
                f"- Requested items: {total_requested}",
                f"- Actual item rows: {total_item_rows}",
                f"- Jobs with item-count mismatches: {mismatched_jobs}",
                *[f"- {key.title()}: {value}" for key, value in totals.items()],
                f"- Pages processed: {total_pages}",
                f"- Sum of per-job elapsed-time estimates: {total_minutes:.2f} minutes",
                f"- Documents in database (excluding records): {document_count or 0}",
                f"- Distinct document IDs: {unique_count or 0}",
                "## Corpus chunk statistics",
                f"- Documents represented in chunks: {chunk_stats['documents']}",
                f"- Total chunks: {chunk_stats['chunks']}",
                f"- Leaf chunks: {chunk_stats['leaf_chunks']}",
                f"- Parent chunks: {chunk_stats['parents']}",
                f"- Estimated leaf-chunk tokens (includes overlap): {chunk_stats['tokens']}",
                f"- Average leaf-chunk tokens: {chunk_stats['average']}",
                f"- Minimum leaf-chunk tokens: {percentile_labels['minimum']}",
                f"- Median leaf-chunk tokens: {percentile_labels['median']}",
                f"- P90 leaf-chunk tokens: {percentile_labels['p90']}",
                f"- Maximum leaf-chunk tokens: {percentile_labels['maximum']}",
                f"- Chunks over configured limit: {chunk_stats['over_limit']}",
                "## Dead-letter items (50 most recently updated failures across all jobs)",
            ]

            if failed_items:
                for item in failed_items:
                    record = item.record if isinstance(item.record, dict) else {}
                    input_path = record.get("path") or record.get("file_path") or "unknown"
                    report.append(f"- Input: `{input_path}`")
                    report.append(f"  - Error: {item.error or 'unknown error'}")
                    report.append(f"  - Attempts: {item.attempts}")
            else:
                report.append("- None")

            report.append("<!-- generated:end -->")

            output = Path("docs/INGEST_REPORT.md")
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text("\n".join(report) + "\n", encoding="utf-8")

            print(f"Report written to: {output}")
            print(f"Jobs included: {len(jobs)}")
            print(
                f"Done: {totals['done']} | "
                f"Skipped: {totals['skipped']} | "
                f"Failed: {totals['failed']}"
            )
            print(f"Pages: {total_pages}")
            print(f"Elapsed: {total_minutes:.2f} minutes")
            print(f"Estimated leaf-chunk tokens: {chunk_stats['tokens']}")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(generate_report())
