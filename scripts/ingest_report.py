"""Generate a Markdown report from the latest document ingestion jobs."""

import asyncio
from pathlib import Path

from sqlalchemy import func, select

from carecover.config import get_settings
from carecover.db.models import Document, IngestItem, IngestJob
from carecover.db.session import make_engine, make_sessionmaker


async def main() -> None:
    settings = get_settings()
    engine = make_engine(settings)
    lines = [
        "# CareCover - Ingestion Report",
        "",
        "<!-- generated:start -->",
        "",
        "## Configuration",
        "",
        f"- Ingestion concurrency: {settings.ingest_concurrency}",
        f"- Ingestion rate limit: {settings.ingest_rpm} requests per minute",
        "",
        "## Latest ingestion jobs",
        "",
    ]

    async with make_sessionmaker(engine)() as session:
        jobs = list(
            await session.scalars(select(IngestJob).order_by(IngestJob.created_at.desc()).limit(2))
        )
        jobs.reverse()

        totals = {
            "queued": 0,
            "running": 0,
            "done": 0,
            "skipped": 0,
            "failed": 0,
        }
        total_pages = 0

        for number, job in enumerate(jobs, start=1):
            items = list(
                await session.scalars(
                    select(IngestItem).where(IngestItem.job_id == job.id).order_by(IngestItem.id)
                )
            )

            counts = {status: 0 for status in totals}
            for item in items:
                counts[item.status] = counts.get(item.status, 0) + 1

            for status in totals:
                totals[status] += counts[status]

            pages = sum(item.pages for item in items)
            total_pages += pages

            last_update = max(
                (item.updated_at for item in items),
                default=job.created_at,
            )
            seconds = max(
                0.0,
                (last_update - job.created_at).total_seconds(),
            )

            lines.extend(
                [
                    f"### Job {number}",
                    "",
                    f"- Requested: {job.requested}",
                    f"- Queued: {counts['queued']}",
                    f"- Running: {counts['running']}",
                    f"- Done: {counts['done']}",
                    f"- Skipped: {counts['skipped']}",
                    f"- Failed: {counts['failed']}",
                    f"- Pages: {pages}",
                    f"- Elapsed time: {seconds:.1f} seconds",
                    "",
                ]
            )

            failed_items = [item for item in items if item.status == "failed"]
            if failed_items:
                lines.extend(["**Failed items:**", ""])
                for item in failed_items:
                    lines.append("")
                    path = item.record.get("path") or item.record.get("file_path", "unknown")
                    lines.append(
                        f"- `{path}`: {item.error or 'No error detail'} (attempts: {item.attempts})"
                    )

        document_count = await session.scalar(
            select(func.count(Document.id)).where(Document.doc_type != "record")
        )
        unique_count = await session.scalar(
            select(func.count(func.distinct(Document.external_id))).where(
                Document.doc_type != "record"
            )
        )

        dead_letters = list(
            await session.scalars(
                select(IngestItem)
                .where(IngestItem.status == "failed")
                .order_by(IngestItem.updated_at.desc())
                .limit(50)
            )
        )

    lines.extend(
        [
            "## Combined results for the two latest jobs",
            "",
            f"- Requested items: {sum(job.requested for job in jobs)}",
            f"- Done: {totals['done']}",
            f"- Skipped: {totals['skipped']}",
            f"- Failed: {totals['failed']}",
            f"- Still queued: {totals['queued']}",
            f"- Still running: {totals['running']}",
            f"- Pages processed: {total_pages}",
            f"- Documents in database (excluding records): {document_count}",
            f"- Distinct document IDs: {unique_count}",
            "",
            "## Dead-letter items",
        ]
    )

    if dead_letters:
        for item in dead_letters:
            lines.append(f"- {item.error or 'No error detail'}")
    else:
        lines.append("- No failed items.")

    lines.extend(["", "<!-- generated:end -->"])
    output = Path("docs/INGEST_REPORT.md")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines), encoding="utf-8")

    print(f"Report written to: {output}")
    print(f"Jobs included: {len(jobs)}")
    print(f"Done: {totals['done']} | Failed: {totals['failed']}")
    print(f"Pages: {total_pages}")
    print(f"Database documents: {document_count}")
    print(f"Distinct IDs: {unique_count}")

    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
