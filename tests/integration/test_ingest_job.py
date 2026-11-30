"""Worker ingestion and chunk persistence tests against real PostgreSQL."""

from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from carecover.config import Settings
from carecover.db.models import Chunk, Document
from carecover.db.session import make_engine, make_sessionmaker
from carecover.ingest.parse import ParsedDoc, ParsedPage
from carecover.llm.doc_meta import DocMeta
from carecover.llm.extract import Extraction
from carecover.workers import ingest


@pytest.fixture
async def session(database_url):
    engine = make_engine(Settings(app_env="ci", database_url=database_url, _env_file=None))
    async with make_sessionmaker(engine)() as db:
        await db.execute(Document.__table__.delete())
        await db.commit()
        yield db
    await engine.dispose()


@pytest.fixture
def parsed():
    return ParsedDoc(
        parser="pymupdf",
        kind="pdf",
        title="Knee Replacement Guidelines",
        pages=[
            ParsedPage(
                1,
                "# Orthopaedics\n\n## Knee replacement\n\n"
                "The package covers total knee replacement. "
                "Pre-authorisation is required.",
                ["Orthopaedics", "Knee replacement"],
            ),
            ParsedPage(
                2,
                "Eligibility and package details must be checked before treatment.",
                ["Orthopaedics", "Knee replacement"],
            ),
        ],
    )


@pytest.fixture
def context():
    return {
        "settings": Settings(
            app_env="ci",
            database_url="postgresql://app:app@localhost:5433/app_test",  # pragma: allowlist secret
            _env_file=None,
            chunk_strategy="structure",
            chunk_tokens=100,
            chunk_overlap=10,
        ),
        "extract": None,
    }


@pytest.fixture
def record(tmp_path):
    path = tmp_path / "knee-replacement.pdf"
    path.write_bytes(b"test PDF content for worker ingestion")
    return {
        "url": "https://example.org/knee-replacement.pdf",
        "source": "worker-test",
        "licence": "CC BY 4.0",
        "title": "Knee Replacement",
        "path": str(path),
        "status": "downloaded",
    }


@pytest.fixture
def item(record):
    return SimpleNamespace(record=record)


async def test_process_creates_document_and_chunks(session, context, item, parsed, monkeypatch):
    monkeypatch.setattr(ingest, "parse_file", lambda path: parsed)

    status, pages = await ingest.process(context, session, item)

    document = await session.scalar(select(Document))
    chunks = list(await session.scalars(select(Chunk).where(Chunk.document_id == document.id)))

    assert status == "done"
    assert pages == 2
    assert document.title == "Knee Replacement Guidelines"
    assert len(chunks) > 0
    assert all(chunk.strategy == "structure" for chunk in chunks)


async def test_process_retry_does_not_duplicate_chunks(session, context, item, parsed, monkeypatch):
    monkeypatch.setattr(ingest, "parse_file", lambda path: parsed)

    first_status, _ = await ingest.process(context, session, item)
    first_count = await session.scalar(select(func.count()).select_from(Chunk))

    second_status, _ = await ingest.process(context, session, item)
    second_count = await session.scalar(select(func.count()).select_from(Chunk))

    assert first_status == "done"
    assert second_status == "skipped"
    assert first_count > 0
    assert second_count == first_count


async def test_extraction_exception_does_not_erase_chunks(
    session, context, item, parsed, monkeypatch
):
    monkeypatch.setattr(ingest, "parse_file", lambda path: parsed)

    async def fail_extraction(*args, **kwargs):
        raise RuntimeError("simulated provider failure")

    monkeypatch.setattr(ingest, "extract", fail_extraction)

    context["extract"] = {
        "schema": DocMeta,
        "prompt": "test prompt",
        "version": "test-v1",
        "chars": 6000,
    }
    context["gateway"] = object()

    class NoWait:
        async def wait(self):
            pass

    context["pace"] = NoWait()

    with pytest.raises(RuntimeError, match="simulated provider failure"):
        await ingest.process(context, session, item)

    count = await session.scalar(select(func.count()).select_from(Chunk))
    assert count > 0


async def test_successful_extraction_refreshes_chunk_metadata(
    session, context, item, parsed, monkeypatch
):
    monkeypatch.setattr(ingest, "parse_file", lambda path: parsed)

    metadata = DocMeta(
        doc_kind="guideline",
        year=2025,
        language="en",
        summary="Guidance for checking knee replacement package eligibility.",
        topics=["Knee replacement"],
        scheme=["PM-JAY"],
        package_code=["PMJAY-123"],
        procedure=["Total knee replacement"],
        rate=[],
        preauth_required=["Yes"],
    )

    async def successful_extraction(*args, **kwargs):
        return Extraction(record=metadata, attempts=1, model="test-model")

    monkeypatch.setattr(ingest, "extract", successful_extraction)

    context["extract"] = {
        "schema": DocMeta,
        "prompt": "test prompt",
        "version": "test-v1",
        "chars": 6000,
    }
    context["gateway"] = object()

    class NoWait:
        async def wait(self):
            pass

    context["pace"] = NoWait()

    status, pages = await ingest.process(context, session, item)

    document = await session.scalar(select(Document))
    chunks = list(await session.scalars(select(Chunk).where(Chunk.document_id == document.id)))

    assert status == "done"
    assert pages == 2
    assert document.metadata_["doc_kind"] == "guideline"
    assert document.metadata_["package_code"] == ["PMJAY-123"]
    assert len(chunks) > 0
    assert all(chunk.metadata_["doc_kind"] == "guideline" for chunk in chunks)
    assert all(chunk.metadata_["package_code"] == ["PMJAY-123"] for chunk in chunks)
