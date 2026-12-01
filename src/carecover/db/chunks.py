"""Persist, replace, inspect, and measure document chunks."""

from __future__ import annotations

import random
from typing import Any

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from carecover.db.models import Chunk, Document, Page
from carecover.ingest.chunk import Piece

BOOKKEEPING_KEYS = {
    "extract",
    "parser",
    "pages",
    "tables",
    "chars",
    "summary",
}


def chunk_metadata(document: Document) -> dict[str, Any]:
    """Copy useful document metadata without parser bookkeeping fields."""
    metadata = {
        key: value
        for key, value in (document.metadata_ or {}).items()
        if key not in BOOKKEEPING_KEYS
    }
    metadata["doc_type"] = document.doc_type
    return metadata


class ChunkRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def pages(self, document_id: int) -> list[tuple[int, str, list[str]]]:
        """Load a document's pages in page order for chunking."""
        rows = await self.session.scalars(
            select(Page).where(Page.document_id == document_id).order_by(Page.page_no)
        )
        return [(page.page_no, page.text, page.headings or []) for page in rows]

    async def exists(self, document_id: int, strategy: str) -> bool:
        """Return whether this document already has chunks for a strategy."""
        chunk_id = await self.session.scalar(
            select(Chunk.id)
            .where(
                Chunk.document_id == document_id,
                Chunk.strategy == strategy,
            )
            .limit(1)
        )
        return chunk_id is not None

    async def todo(
        self,
        strategy: str,
        *,
        rebuild: bool = False,
    ) -> list[Document]:
        """Find parsed documents that need chunks for the selected strategy."""
        statement = select(Document).where(Document.doc_type != "record").order_by(Document.id)

        if not rebuild:
            statement = statement.where(
                ~select(Chunk.id)
                .where(
                    Chunk.document_id == Document.id,
                    Chunk.strategy == strategy,
                )
                .exists()
            )

        return list(await self.session.scalars(statement))

    async def replace(
        self,
        document: Document,
        strategy: str,
        pieces: list[Piece],
    ) -> int:
        """Atomically replace a document's chunks for one strategy."""
        # Validate the complete input before touching existing chunks.
        ordinals = [piece.ordinal for piece in pieces]
        if len(ordinals) != len(set(ordinals)):
            raise ValueError("Chunk ordinals must be unique")

        parents = {piece.ordinal: piece for piece in pieces if piece.kind == "parent"}

        for piece in pieces:
            if piece.kind == "parent" and piece.parent is not None:
                raise ValueError(f"Parent chunk ordinal {piece.ordinal} cannot have a parent")

            if piece.parent is not None:
                parent = parents.get(piece.parent)
                if parent is None:
                    raise ValueError(
                        f"Missing parent ordinal {piece.parent} for chunk ordinal {piece.ordinal}"
                    )

        await self.session.execute(
            delete(Chunk).where(
                Chunk.document_id == document.id,
                Chunk.strategy == strategy,
            )
        )

        metadata = chunk_metadata(document)
        inserted: dict[int, Chunk] = {}

        # Insert parents first so children can reference their database IDs.
        for piece in pieces:
            if piece.kind != "parent":
                continue

            row = Chunk(
                document_id=document.id,
                parent_id=None,
                strategy=strategy,
                ordinal=piece.ordinal,
                kind=piece.kind,
                page_no=piece.page_no,
                page_end=piece.page_end,
                headings=piece.headings,
                metadata_=metadata,
                tokens=piece.tokens,
                sha256=piece.sha256,
                text=piece.text,
            )
            self.session.add(row)
            await self.session.flush()
            inserted[piece.ordinal] = row

        for piece in pieces:
            if piece.kind == "parent":
                continue

            parent_id = inserted[piece.parent].id if piece.parent is not None else None

            row = Chunk(
                document_id=document.id,
                parent_id=parent_id,
                strategy=strategy,
                ordinal=piece.ordinal,
                kind=piece.kind,
                page_no=piece.page_no,
                page_end=piece.page_end,
                headings=piece.headings,
                metadata_=metadata,
                tokens=piece.tokens,
                sha256=piece.sha256,
                text=piece.text,
            )
            self.session.add(row)

        await self.session.flush()
        return len(pieces)

    async def refresh_metadata(self, document: Document) -> int:
        """Refresh chunk metadata after document extraction is enriched."""
        result = await self.session.execute(select(Chunk).where(Chunk.document_id == document.id))
        rows = result.scalars().all()
        metadata = chunk_metadata(document)

        for row in rows:
            row.metadata_ = metadata

        await self.session.flush()
        return len(rows)

    async def stats(
        self,
        strategy: str,
        *,
        limit_tokens: int = 400,
    ) -> dict[str, Any]:
        """Return corpus-wide chunk quality and size statistics."""
        if limit_tokens < 1:
            raise ValueError("limit_tokens must be positive")

        total, parents, documents = (
            await self.session.execute(
                select(
                    func.count(Chunk.id),
                    func.count(Chunk.id).filter(Chunk.kind == "parent"),
                    func.count(func.distinct(Chunk.document_id)),
                ).where(Chunk.strategy == strategy)
            )
        ).one()

        leaf_filter = (
            Chunk.strategy == strategy,
            Chunk.kind != "parent",
        )

        values = await self.session.execute(
            select(
                func.sum(Chunk.tokens),
                func.min(Chunk.tokens),
                func.max(Chunk.tokens),
                func.avg(Chunk.tokens),
            ).where(*leaf_filter)
        )
        token_sum, minimum, maximum, average = values.one()

        histogram_rows = await self.session.execute(
            select(Chunk.kind, func.count())
            .where(Chunk.strategy == strategy)
            .group_by(Chunk.kind)
            .order_by(Chunk.kind)
        )

        duplicate_rows = await self.session.execute(
            select(func.count()).select_from(
                select(Chunk.sha256)
                .where(*leaf_filter)
                .group_by(Chunk.sha256)
                .having(func.count() > 1)
                .subquery()
            )
        )

        ordered_tokens = select(Chunk.tokens).where(*leaf_filter).order_by(Chunk.tokens)
        token_values = list(await self.session.scalars(ordered_tokens))
        n = len(token_values)

        def percentile(fraction: float) -> int | None:
            if not n:
                return None
            index = round((n - 1) * fraction)
            return token_values[index]

        histogram = []
        bin_size = 50

        for start in range(0, limit_tokens + 1, bin_size):
            end = min(start + bin_size - 1, limit_tokens)
            count = sum(start <= value <= end for value in token_values)

            histogram.append(
                {
                    "range": f"{start}-{end}",
                    "count": count,
                }
            )

        over_limit_count = sum(value > limit_tokens for value in token_values)
        if over_limit_count:
            histogram.append(
                {
                    "range": f">{limit_tokens}",
                    "count": over_limit_count,
                }
            )

        return {
            "strategy": strategy,
            "documents": documents or 0,
            "chunks": total or 0,
            "leaf_chunks": n,
            "parents": parents or 0,
            "tokens": int(token_sum or 0),
            "minimum": minimum,
            "p10": percentile(0.10),
            "median": percentile(0.50),
            "p90": percentile(0.90),
            "maximum": maximum,
            "average": round(float(average or 0), 1),
            "tiny": sum(value < 40 for value in token_values),
            "over_limit": over_limit_count,
            "histogram": histogram,
            "duplicate_hash_groups": duplicate_rows.scalar_one(),
            "kinds": dict(histogram_rows.all()),
        }

    async def sample(
        self,
        strategy: str,
        *,
        count: int = 5,
        seed: int = 3,
    ) -> list[Chunk]:
        """Return a reproducible, document-balanced sample of leaf chunks."""
        if count < 0:
            raise ValueError("count must be non-negative")

        rows = list(
            await self.session.scalars(
                select(Chunk)
                .where(
                    Chunk.strategy == strategy,
                    Chunk.kind != "parent",
                )
                .order_by(Chunk.id)
            )
        )

        if count == 0 or not rows:
            return []

        # Group eligible chunks so large documents cannot dominate the sample.
        chunks_by_document: dict[int, list[Chunk]] = {}
        for row in rows:
            chunks_by_document.setdefault(row.document_id, []).append(row)

        rng = random.Random(seed)
        document_ids = list(chunks_by_document)
        rng.shuffle(document_ids)

        for chunks in chunks_by_document.values():
            rng.shuffle(chunks)

        # Select one chunk per document in each round.
        sampled: list[Chunk] = []
        target = min(count, len(rows))

        while len(sampled) < target:
            for document_id in document_ids:
                available = chunks_by_document[document_id]
                if available:
                    sampled.append(available.pop())

                    if len(sampled) == target:
                        break

        return sampled
