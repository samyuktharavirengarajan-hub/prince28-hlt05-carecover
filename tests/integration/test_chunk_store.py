"""Chunk repository persistence tests against real PostgreSQL."""

import pytest
from sqlalchemy import select

from carecover.config import Settings
from carecover.db.chunks import ChunkRepository
from carecover.db.models import Chunk, Document
from carecover.db.session import make_engine, make_sessionmaker
from carecover.ingest.chunk import Piece


@pytest.fixture
async def session(database_url):
    engine = make_engine(Settings(app_env="ci", database_url=database_url, _env_file=None))
    async with make_sessionmaker(engine)() as db:
        await db.execute(Document.__table__.delete())
        await db.commit()
        yield db
    await engine.dispose()


@pytest.fixture
async def document(session):
    doc = Document(
        external_id="chunk-test-001",
        title="PM-JAY Knee Replacement Guidelines",
        doc_type="pdf",
        sha256="ab" * 32,
        metadata_={
            "parser": "pymupdf",
            "pages": 12,
            "source": "test-manual",
            "scheme": ["PM-JAY"],
        },
    )
    session.add(doc)
    await session.commit()
    return doc


async def test_replace_persists_parent_child_links_and_metadata(session, document):
    repository = ChunkRepository(session)

    pieces = [
        Piece(
            ordinal=0,
            kind="parent",
            text="Knee replacement coverage and package details.",
            page_no=10,
            page_end=11,
            headings=["Orthopaedics", "Knee replacement"],
        ),
        Piece(
            ordinal=1,
            kind="text",
            text="The package covers total knee replacement.",
            page_no=10,
            page_end=10,
            headings=["Orthopaedics", "Knee replacement"],
            parent=0,
        ),
        Piece(
            ordinal=2,
            kind="text",
            text="Pre-authorisation is required.",
            page_no=11,
            page_end=11,
            headings=["Orthopaedics", "Knee replacement"],
            parent=0,
        ),
    ]

    inserted = await repository.replace(document, "structure", pieces)
    await session.commit()

    assert inserted == 3
    assert await repository.exists(document.id, "structure")

    rows = list(
        await session.scalars(
            select(Chunk)
            .where(
                Chunk.document_id == document.id,
                Chunk.strategy == "structure",
            )
            .order_by(Chunk.ordinal)
        )
    )

    assert len(rows) == 3

    parent, child_one, child_two = rows

    assert parent.kind == "parent"
    assert parent.parent_id is None

    assert child_one.parent_id == parent.id
    assert child_two.parent_id == parent.id

    for row in rows:
        assert row.metadata_["source"] == "test-manual"
        assert row.metadata_["scheme"] == ["PM-JAY"]
        assert row.metadata_["doc_type"] == "pdf"
        assert "parser" not in row.metadata_
        assert "pages" not in row.metadata_


async def test_replace_is_idempotent(session, document):
    repository = ChunkRepository(session)

    first = [
        Piece(
            ordinal=0,
            kind="text",
            text="Original knee replacement content.",
            page_no=1,
            page_end=1,
        ),
    ]

    second = [
        Piece(
            ordinal=0,
            kind="text",
            text="Updated knee replacement content.",
            page_no=2,
            page_end=2,
        ),
    ]

    assert await repository.replace(document, "structure", first) == 1
    await session.commit()

    assert await repository.replace(document, "structure", second) == 1
    await session.commit()

    rows = list(
        await session.scalars(
            select(Chunk).where(
                Chunk.document_id == document.id,
                Chunk.strategy == "structure",
            )
        )
    )

    assert len(rows) == 1
    assert rows[0].text == "Updated knee replacement content."
    assert rows[0].page_no == 2


async def test_invalid_parent_does_not_delete_existing_chunks(session, document):
    repository = ChunkRepository(session)

    original = [
        Piece(
            ordinal=0,
            kind="text",
            text="Existing valid chunk content.",
            page_no=1,
            page_end=1,
        ),
    ]

    await repository.replace(document, "structure", original)
    await session.commit()

    invalid = [
        Piece(
            ordinal=1,
            kind="text",
            text="This chunk references a missing parent.",
            page_no=2,
            page_end=2,
            parent=99,
        ),
    ]

    with pytest.raises(ValueError, match="Missing parent ordinal 99"):
        await repository.replace(document, "structure", invalid)

    rows = list(
        await session.scalars(
            select(Chunk).where(
                Chunk.document_id == document.id,
                Chunk.strategy == "structure",
            )
        )
    )

    assert len(rows) == 1
    assert rows[0].text == "Existing valid chunk content."


async def test_refresh_metadata_updates_existing_chunks(session, document):
    repository = ChunkRepository(session)

    pieces = [
        Piece(
            ordinal=0,
            kind="text",
            text="Total knee replacement package details.",
            page_no=10,
            page_end=10,
            headings=["Orthopaedics", "Knee replacement"],
        ),
    ]

    await repository.replace(document, "structure", pieces)
    await session.commit()

    document.metadata_ = {
        **document.metadata_,
        "doc_kind": "package_manual",
        "summary": "PM-JAY orthopaedic package guidance",
        "package_code": "PMJAY-123",
        "extract": {"status": "success"},
        "parser": "pymupdf",
        "pages": 12,
    }

    await repository.refresh_metadata(document)
    await session.commit()

    rows = list(
        await session.scalars(
            select(Chunk).where(
                Chunk.document_id == document.id,
                Chunk.strategy == "structure",
            )
        )
    )

    assert len(rows) == 1

    metadata = rows[0].metadata_

    assert metadata["source"] == "test-manual"
    assert metadata["scheme"] == ["PM-JAY"]
    assert metadata["doc_type"] == "pdf"
    assert metadata["doc_kind"] == "package_manual"
    assert "summary" not in metadata
    assert metadata["package_code"] == "PMJAY-123"

    assert "parser" not in metadata
    assert "pages" not in metadata
    assert "extract" not in metadata


async def test_stats_and_sample_measure_leaf_chunks(session, document):
    repository = ChunkRepository(session)

    repeated_text = "A" * 160

    pieces = [
        Piece(
            ordinal=0,
            kind="parent",
            text="Parent section for knee replacement.",
            page_no=1,
            page_end=2,
        ),
        Piece(
            ordinal=1,
            kind="text",
            text=repeated_text,
            page_no=1,
            page_end=1,
            parent=0,
        ),
        Piece(
            ordinal=2,
            kind="text",
            text="B" * 200,
            page_no=2,
            page_end=2,
            parent=0,
        ),
        Piece(
            ordinal=3,
            kind="text",
            text=repeated_text,
            page_no=2,
            page_end=2,
            parent=0,
        ),
    ]

    await repository.replace(document, "structure", pieces)
    await session.commit()

    stats = await repository.stats("structure", limit_tokens=45)

    assert stats["documents"] == 1
    assert stats["chunks"] == 4
    assert stats["parents"] == 1
    assert stats["leaf_chunks"] == 3
    assert stats["tokens"] == 130
    assert stats["minimum"] == 40
    assert stats["maximum"] == 50
    assert stats["median"] == 40
    assert stats["over_limit"] == 1
    assert stats["histogram"] == [
        {"range": "0-45", "count": 2},
        {"range": ">45", "count": 1},
    ]
    assert sum(bucket["count"] for bucket in stats["histogram"]) == 3
    assert stats["duplicate_hash_groups"] == 1
    assert stats["kinds"] == {"parent": 1, "text": 3}

    first_sample = await repository.sample("structure", count=2, seed=11)
    second_sample = await repository.sample("structure", count=2, seed=11)

    assert [row.id for row in first_sample] == [row.id for row in second_sample]
    assert len(first_sample) == 2
    assert all(row.kind != "parent" for row in first_sample)

    all_leaves = await repository.sample("structure", count=10)
    assert len(all_leaves) == 3

    with pytest.raises(ValueError, match="count must be non-negative"):
        await repository.sample("structure", count=-1)

    with pytest.raises(ValueError, match="limit_tokens must be positive"):
        await repository.stats("structure", limit_tokens=0)

    # Verify that sampling covers multiple documents before
    # selecting additional chunks from the same document.
    second_document = Document(
        external_id="chunk-test-002",
        title="PM-JAY Cardiology Guidelines",
        doc_type="pdf",
        sha256="cd" * 32,
        metadata_={"parser": "pymupdf", "pages": 2},
    )
    session.add(second_document)
    await session.flush()
    await repository.replace(
        second_document,
        "structure",
        [
            Piece(
                ordinal=0,
                kind="text",
                text="Cardiology package coverage details.",
                page_no=1,
                page_end=1,
            ),
        ],
    )
    await session.commit()

    balanced_sample = await repository.sample("structure", count=3, seed=11)
    assert len(balanced_sample) == 3
    assert len({row.document_id for row in balanced_sample}) == 2

    repeated_sample = await repository.sample("structure", count=3, seed=11)
    assert [row.id for row in balanced_sample] == [row.id for row in repeated_sample]
