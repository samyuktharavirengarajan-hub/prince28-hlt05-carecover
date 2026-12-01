import pytest

from carecover.ingest.chunk import chunk_pages, estimate_tokens


def test_estimate_tokens():
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") == 1
    assert estimate_tokens("abcde") == 2


def test_fixed_chunks_respect_size_and_ordinals():
    chunks = chunk_pages(
        [(1, "word " * 500, [])],
        strategy="fixed",
        max_tokens=100,
        overlap=10,
    )

    assert len(chunks) > 1
    assert [c.ordinal for c in chunks] == list(range(len(chunks)))
    assert all(c.tokens <= 100 for c in chunks)
    assert all(c.page_no == 1 and c.page_end == 1 for c in chunks)


def test_fixed_chunks_preserve_page_metadata():
    chunks = chunk_pages(
        [(3, "first page", ["PM-JAY"]), (4, "second page", ["CMCHIS"])],
        strategy="fixed",
        max_tokens=100,
        overlap=10,
    )

    assert chunks[0].page_no == 3
    assert chunks[0].headings == ["PM-JAY"]
    assert chunks[1].page_no == 4
    assert chunks[1].headings == ["CMCHIS"]


def test_structure_chunks_capture_heading_hierarchy():
    chunks = chunk_pages(
        [(1, "# PM-JAY\n\n## Eligibility\n\nBeneficiary must qualify.", [])],
        strategy="structure",
        max_tokens=100,
    )

    assert any(c.headings == ["PM-JAY", "Eligibility"] for c in chunks)


def test_structure_recognises_tables():
    text = "# Packages\n\n| Package | Code |\n|---|---|\n| Knee replacement | KNEE001 |\n"

    chunks = chunk_pages([(1, text, [])], max_tokens=100)

    assert any(c.kind == "table" for c in chunks)


def test_large_table_repeats_header():
    text = "# Packages\n\n| Package | Code | Rate |\n|---|---|---:|\n" + "".join(
        f"| Procedure {i} | CODE{i} | {i * 1000} |\n" for i in range(10)
    )

    chunks = chunk_pages([(1, text, [])], max_tokens=25)

    tables = [c for c in chunks if c.kind == "table"]

    assert len(tables) > 1
    assert all("| Package | Code | Rate |" in c.text for c in tables)


def test_list_items_keep_their_bullet_markers():
    items = [
        "- Beneficiary must satisfy eligibility requirements.",
        "- Hospital must be empanelled.",
        "- Pre-authorisation may be required.",
    ]

    text = "# Eligibility\n\n" + "\n".join(items)
    chunks = chunk_pages([(1, text, [])], max_tokens=20)

    lists = [c for c in chunks if c.kind == "list"]
    combined = "\n".join(c.text for c in lists)

    for item in items:
        assert combined.count(item) == 1


def test_code_comments_are_not_headings():
    text = "# Code\n\n```python\n# This is a comment, not a heading.\nprint('hello')\n```\n"

    chunks = chunk_pages([(1, text, [])], max_tokens=100)

    code = [c for c in chunks if c.kind == "code"]

    assert len(code) == 1
    assert "# This is a comment, not a heading." in code[0].text


def test_parent_child_relationships():
    text = "# Section\n\n" + "\n\n".join(f"Paragraph {i}. " + "word " * 40 for i in range(5))

    chunks = chunk_pages([(1, text, [])], max_tokens=50)

    parents = {c.ordinal for c in chunks if c.kind == "parent"}
    children = [c for c in chunks if c.kind != "parent"]

    assert parents
    assert children
    assert all(c.parent in parents for c in children)


def test_large_section_creates_multiple_parents_without_loss():
    paragraphs = [f"Unique paragraph marker {i}. " + "word " * 190 for i in range(15)]
    text = "# Large Section\n\n" + "\n\n".join(paragraphs)

    chunks = chunk_pages([(1, text, [])], max_tokens=110)

    parents = [c for c in chunks if c.kind == "parent"]
    children = [c for c in chunks if c.kind != "parent"]

    assert len(parents) > 1
    assert len(children) >= len(paragraphs)

    combined = "\n".join(c.text for c in children)

    for i in range(15):
        assert f"Unique paragraph marker {i}" in combined


def test_chunk_hash_is_stable():
    first = chunk_pages([(1, "Stable content.", [])], max_tokens=100)
    second = chunk_pages([(1, "Stable content.", [])], max_tokens=100)

    assert first[0].sha256 == second[0].sha256
    assert len(first[0].sha256) == 64


def test_unknown_strategy_raises():
    with pytest.raises(ValueError, match="Unknown chunking strategy"):
        chunk_pages([(1, "text", [])], strategy="unknown")


def test_invalid_chunk_size_raises():
    with pytest.raises(ValueError, match="max_tokens"):
        chunk_pages([(1, "text", [])], max_tokens=0)


def test_invalid_overlap_raises():
    with pytest.raises(ValueError, match="overlap"):
        chunk_pages(
            [(1, "text", [])],
            strategy="fixed",
            max_tokens=10,
            overlap=10,
        )


def test_fixed_chunks_skip_empty_and_whitespace_pages():
    chunks = chunk_pages(
        [
            (1, "", []),
            (2, "   \n\t  ", []),
            (3, "Valid beneficiary information.", ["Eligibility"]),
        ],
        strategy="fixed",
        max_tokens=100,
        overlap=10,
    )

    assert len(chunks) == 1
    assert chunks[0].text == "Valid beneficiary information."
    assert chunks[0].page_no == 3
    assert chunks[0].tokens > 0


def test_structure_chunks_skip_empty_and_whitespace_pages():
    chunks = chunk_pages(
        [
            (1, "", []),
            (2, "   \n\t  ", []),
            (3, "# Eligibility\n\nBeneficiary must qualify.", []),
        ],
        strategy="structure",
        max_tokens=100,
    )

    assert chunks
    assert all(chunk.text.strip() for chunk in chunks)
    assert all(chunk.tokens > 0 for chunk in chunks)


def test_list_continuation_lines_stay_with_their_item():
    from carecover.ingest.chunk import _parse_blocks

    blocks = _parse_blocks([(1, "- First item\n  Explanation for first item\n- Second item", [])])

    lists = [block for block in blocks if block.kind == "list"]

    assert len(lists) == 1
    assert "Explanation for first item" in lists[0].text


def test_oversized_table_row_fragments_keep_header_context():
    from carecover.ingest.chunk import _split_table, estimate_tokens

    header = "| Procedure | Description |"
    table = header + "\n|---|---|\n| Knee replacement | " + "detailed description " * 30 + "|\n"

    chunks = _split_table(table, max_tokens=25)

    assert len(chunks) > 1
    assert all(header in chunk for chunk in chunks)
    assert all(estimate_tokens(chunk) <= 25 for chunk in chunks)
