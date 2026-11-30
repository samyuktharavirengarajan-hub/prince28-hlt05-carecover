"""Fixed-size and structure-aware document chunking."""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass, field

from carecover.ingest.parse import FENCE, HEADING, heading_title

CHARS_PER_TOKEN = 4
PARENT_TOKENS = 1200
MIN_TOKENS = 40

Pages = list[tuple[int, str, list[str]]]


def estimate_tokens(value: str) -> int:
    """Estimate tokens using four characters per token."""
    return max(1, math.ceil(len(value) / CHARS_PER_TOKEN)) if value else 0


@dataclass
class Piece:
    ordinal: int
    kind: str
    text: str
    page_no: int
    page_end: int
    headings: list[str] = field(default_factory=list)
    parent: int | None = None

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)

    @property
    def sha256(self) -> str:
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()


@dataclass
class _Block:
    kind: str
    text: str
    page_no: int
    headings: list[str]


def _split_text(text: str, max_tokens: int, overlap: int) -> list[str]:
    """Split oversized text into character windows with overlap."""
    width = max_tokens * CHARS_PER_TOKEN
    overlap_chars = min(overlap * CHARS_PER_TOKEN, width - 1)

    text = text.strip()
    if not text:
        return []

    if len(text) <= width:
        return [text]

    result = []
    start = 0
    while start < len(text):
        end = min(start + width, len(text))

        # Prefer a nearby word boundary without making a tiny chunk.
        if end < len(text):
            boundary = text.rfind(" ", start + width // 2, end)
            if boundary > start:
                end = boundary

        piece = text[start:end].strip()
        if piece:
            result.append(piece)

        if end >= len(text):
            break
        start = max(start + 1, end - overlap_chars)

    return result


def _split_table(text: str, max_tokens: int) -> list[str]:
    """Split a large Markdown table between rows and repeat its header."""
    lines = text.splitlines()
    if len(lines) <= 2:
        return _split_text(text, max_tokens, 0)

    header = lines[:2]
    rows = lines[2:]
    result = []
    current = list(header)
    limit = max_tokens * CHARS_PER_TOKEN

    for row in rows:
        candidate = current + [row]
        if len("\n".join(candidate)) > limit and len(current) > 2:
            result.append("\n".join(current))
            current = list(header) + [row]
        else:
            current.append(row)

    if len(current) > 2 or not result:
        result.append("\n".join(current))

        # A single exceptionally long row still needs splitting.
    # Repeat the header in every fragment to preserve column context.
    expanded = []
    for table in result:
        if estimate_tokens(table) > max_tokens:
            table_lines = table.splitlines()
            header_text = "\n".join(table_lines[:2])
            header_tokens = estimate_tokens(header_text)
            row_text = "\n".join(table_lines[2:])
            remaining_tokens = max_tokens - header_tokens - 1

            if remaining_tokens < 1:
                raise ValueError("Table header is too large for the configured token limit")

            for fragment in _split_text(row_text, remaining_tokens, 0):
                expanded.append(f"{header_text}\n{fragment}")
        else:
            expanded.append(table)

    return expanded


def _split_list(text: str, max_tokens: int) -> list[str]:
    """Split lists between complete items, never through a bullet marker."""
    lines = text.splitlines()
    items: list[str] = []
    current: list[str] = []

    for line in lines:
        if re.match(r"^\s*(?:[-*+]|\d+[.)])\s+", line):
            if current:
                items.append("\n".join(current))
            current = [line]
        elif current:
            current.append(line)
        else:
            current = [line]

    if current:
        items.append("\n".join(current))

    chunks: list[str] = []
    current_items: list[str] = []

    for item in items:
        candidate = "\n".join(current_items + [item])

        if current_items and estimate_tokens(candidate) > max_tokens:
            chunks.append("\n".join(current_items))
            current_items = [item]
        else:
            current_items.append(item)
        # An individual oversized item is split only as a last resort.
        if estimate_tokens(item) > max_tokens and len(current_items) == 1:
            chunks.extend(_split_text(item, max_tokens, 0))
            current_items = []

    if current_items:
        chunks.append("\n".join(current_items))

    return chunks


def _parse_blocks(pages: Pages) -> list[_Block]:
    """Recognise headings, code, tables, lists and paragraphs."""
    blocks: list[_Block] = []

    for page_no, page_text, page_headings in pages:
        headings = list(page_headings or [])
        lines = page_text.splitlines()
        paragraph: list[str] = []
        code: list[str] = []
        in_code = False
        fence_char = None

        def flush_paragraph(
            headings,
            paragraph=paragraph,
            page_no=page_no,
        ) -> None:
            if paragraph:
                value = "\n".join(paragraph).strip()
                if value:
                    blocks.append(_Block("text", value, page_no, list(headings)))
                paragraph.clear()

        i = 0
        while i < len(lines):
            line = lines[i]
            fence_match = FENCE.match(line.strip())

            if in_code:
                code.append(line)
                if fence_match and fence_match.group(0)[0] == fence_char:
                    blocks.append(_Block("code", "\n".join(code), page_no, list(headings)))
                    code.clear()
                    in_code = False
                i += 1
                continue

            if fence_match:
                flush_paragraph(headings)
                in_code = True
                fence_char = fence_match.group(0)[0]
                code = [line]
                i += 1
                continue

            heading_match = HEADING.match(line)
            if heading_match:
                flush_paragraph(headings)
                level = len(heading_match.group(1))
                title = heading_title(heading_match.group(2))
                headings = headings[: level - 1] + [title]
                blocks.append(_Block("heading", line, page_no, list(headings)))
                i += 1
                continue

            # Markdown table: a pipe-delimited header followed by a separator.
            if "|" in line and i + 1 < len(lines) and re.search(r"\|?\s*:?-{3,}", lines[i + 1]):
                flush_paragraph(headings)
                table_lines = [line, lines[i + 1]]
                i += 2
                while i < len(lines) and "|" in lines[i]:
                    table_lines.append(lines[i])
                    i += 1
                blocks.append(_Block("table", "\n".join(table_lines), page_no, list(headings)))
                continue

            if re.match(r"^\s*(?:[-*+]|\d+[.)])\s+", line):
                flush_paragraph(headings)
                list_lines = [line]
                i += 1

                while i < len(lines):
                    next_line = lines[i]
                    is_bullet = bool(re.match(r"^\s*(?:[-*+]|\d+[.)])\s+", next_line))
                    is_continuation = bool(next_line.strip()) and next_line[:1].isspace()

                    if not (is_bullet or is_continuation):
                        break

                    list_lines.append(next_line)
                    i += 1

                blocks.append(_Block("list", "\n".join(list_lines), page_no, list(headings)))
                continue

            if not line.strip():
                flush_paragraph(headings)
            else:
                paragraph.append(line)
            i += 1

        if in_code and code:
            blocks.append(_Block("code", "\n".join(code), page_no, list(headings)))
        flush_paragraph(headings)

    return blocks


def _fixed_chunks(pages: Pages, max_tokens: int, overlap: int) -> list[Piece]:
    pieces: list[Piece] = []
    for page_no, page_text, page_headings in pages:
        for part in _split_text(page_text, max_tokens, overlap):
            pieces.append(
                Piece(
                    ordinal=len(pieces),
                    kind="text",
                    text=part,
                    page_no=page_no,
                    page_end=page_no,
                    headings=list(page_headings or []),
                )
            )
    return pieces


def _structure_chunks(pages: Pages, max_tokens: int) -> list[Piece]:
    blocks = _parse_blocks(pages)
    sections: list[list[_Block]] = []
    current: list[_Block] = []
    current_path: tuple[str, ...] | None = None

    for block in blocks:
        path = tuple(block.headings)
        if current and path != current_path:
            sections.append(current)
            current = []
        current_path = path
        current.append(block)

    if current:
        sections.append(current)

    output: list[Piece] = []

    for section in sections:
        path = list(section[0].headings)
        packed: list[tuple[str, str, int, int]] = []
        text_parts: list[str] = []
        kinds: list[str] = []
        start_page = section[0].page_no
        end_page = start_page
        limit = max_tokens * CHARS_PER_TOKEN

        def flush(start_page, end_page, packed=packed) -> None:
            nonlocal text_parts, kinds
            value = "\n\n".join(text_parts).strip()
            if value:
                kind = kinds[0] if len(set(kinds)) == 1 else "text"
                packed.append((kind, value, start_page, end_page))
            text_parts = []
            kinds = []

        for block in section:
            if block.kind == "heading":
                continue

            if block.kind == "table":
                parts = _split_table(block.text, max_tokens)
            elif block.kind == "list":
                parts = _split_list(block.text, max_tokens)
            elif block.kind == "code":
                parts = (
                    [block.text]
                    if estimate_tokens(block.text) <= max_tokens
                    else _split_text(block.text, max_tokens, 0)
                )
            else:
                # Keep paragraphs intact when possible; split long paragraphs
                # at word boundaries when they exceed the target size.
                parts = _split_text(block.text, max_tokens, 0)

            for part in parts:
                if text_parts and len("\n\n".join(text_parts + [part])) > limit:
                    flush(start_page, end_page)
                    start_page = block.page_no

                if not text_parts:
                    start_page = block.page_no
                end_page = block.page_no
                text_parts.append(part)
                kinds.append(block.kind)

        flush(start_page, end_page)

        # Merge very small trailing pieces into their preceding neighbour.
        merged: list[tuple[str, str, int, int]] = []
        for item in packed:
            if (
                merged
                and estimate_tokens(item[1]) < MIN_TOKENS
                and estimate_tokens(merged[-1][1] + "\n\n" + item[1]) <= max_tokens
            ):
                previous = merged.pop()
                merged.append(
                    (
                        "text",
                        previous[1] + "\n\n" + item[1],
                        previous[2],
                        item[3],
                    )
                )
            else:
                merged.append(item)

        # Group child chunks under parents without truncating section content.
        if len(merged) > 1:
            groups: list[list[tuple[str, str, int, int]]] = []
            current_group: list[tuple[str, str, int, int]] = []
            current_tokens = 0

            for item in merged:
                item_tokens = estimate_tokens(item[1])

                if current_group and current_tokens + item_tokens > PARENT_TOKENS:
                    groups.append(current_group)
                    current_group = []
                    current_tokens = 0

                current_group.append(item)
                current_tokens += item_tokens

            if current_group:
                groups.append(current_group)

            for group in groups:
                parent_ordinal = len(output)
                parent_text = "\n\n".join(item[1] for item in group)

                output.append(
                    Piece(
                        ordinal=parent_ordinal,
                        kind="parent",
                        text=parent_text,
                        page_no=group[0][2],
                        page_end=group[-1][3],
                        headings=path,
                    )
                )

                for kind, value, page_no, page_end in group:
                    output.append(
                        Piece(
                            ordinal=len(output),
                            kind=kind,
                            text=value,
                            page_no=page_no,
                            page_end=page_end,
                            headings=path,
                            parent=parent_ordinal,
                        )
                    )
        else:
            for kind, value, page_no, page_end in merged:
                output.append(
                    Piece(
                        ordinal=len(output),
                        kind=kind,
                        text=value,
                        page_no=page_no,
                        page_end=page_end,
                        headings=path,
                    )
                )
    return output


def chunk_pages(
    pages: Pages,
    strategy: str = "structure",
    max_tokens: int = 400,
    overlap: int = 60,
) -> list[Piece]:
    """Chunk parsed pages using fixed windows or document structure."""
    if strategy not in {"fixed", "structure"}:
        raise ValueError(f"Unknown chunking strategy: {strategy}")
    if max_tokens < 1:
        raise ValueError("max_tokens must be at least 1")
    if strategy == "fixed" and (overlap < 0 or overlap >= max_tokens):
        raise ValueError("overlap must be non-negative and smaller than max_tokens")
    if strategy == "fixed":
        return _fixed_chunks(pages, max_tokens, overlap)
    return _structure_chunks(pages, max_tokens)
