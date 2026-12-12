"""Structure-aware chunking.

Evolved from bootdev's `semantic_chunk` (sentence windows with overlap), with three changes for
real documents:
  * chunks never cross a section heading, and carry the heading path ("3 Fees > 3.2 Late fees");
  * tables are kept whole as Markdown, or split by rows with the header row repeated;
  * every chunk remembers the pages it came from, so answers can cite them.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, Literal

ElementKind = Literal["heading", "text", "table"]


@dataclass(frozen=True)
class Element:
    """One block of a parsed document (produced by ingest.parse)."""

    kind: ElementKind
    text: str
    page: int | None = None
    level: int = 1  # heading level, 1 = top


@dataclass
class Chunk:
    kind: Literal["text", "table"]
    content: str
    section_path: str
    page_start: int | None
    page_end: int | None
    index: int = 0

    def embedding_text(self) -> str:
        """Text sent to the embedder: the heading path gives context the chunk itself lacks."""
        return retrieval_text(self.kind, self.section_path, self.content)


def retrieval_text(kind: str, section_path: str, content: str) -> str:
    """What the embedder and the reranker see. Tables are linearised row by row
    ("Plan: Enterprise; Uptime SLA: 99.99%"): models trained on prose score Markdown grids
    poorly. The stored content stays Markdown for display and for the LLM."""
    body = table_to_text(content) if kind == "table" else content
    return f"{section_path}\n{body}" if section_path else body


def table_to_text(markdown: str) -> str:
    rows = [line.strip() for line in markdown.splitlines() if line.strip().startswith("|")]
    other = [line for line in markdown.splitlines() if line.strip() and not line.strip().startswith("|")]
    cells = [[c.strip() for c in row.strip("|").split("|")] for row in rows]
    cells = [r for r in cells if not all(set(c) <= set("-: ") for c in r)]  # separator rows
    if len(cells) < 2:
        return markdown
    header, body = cells[0], cells[1:]
    lines = [
        "; ".join(f"{h}: {v}" if h else v for h, v in zip(header, row) if v)
        for row in body
    ]
    return "\n".join(other + lines)


# --- sanitising (documents may come from people the user doesn't know) -------------------------

# Zero-width and bidi-control characters are a common way to hide text from a human reader.
_INVISIBLE = re.compile("[​-‏‪-‮⁠-⁤⁦-⁩﻿­]")


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFKC", text)
    text = _INVISIBLE.sub("", text)
    text = "".join(ch for ch in text if ch in "\n\t" or unicodedata.category(ch)[0] != "C")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


# --- sentence windows (bootdev semantic_chunk, generalised from sentence count to word budget) ---

_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+")


def split_sentences(text: str) -> list[str]:
    return [s for s in _SENTENCE_SPLIT.split(text) if s.strip()]


def semantic_chunk(sentences: list[str], max_words: int, overlap: int = 0) -> list[list[str]]:
    """Group consecutive sentences into windows of at most `max_words` words.

    Same loop as bootdev's version: when the window is full, emit it and keep the last
    `overlap` sentences as the start of the next one. A single sentence longer than the
    budget becomes its own window rather than being cut mid-sentence.
    """
    windows: list[list[str]] = []
    current: list[str] = []
    words = 0
    for sentence in sentences:
        n = len(sentence.split())
        if current and words + n > max_words:
            windows.append(current)
            current = current[-overlap:] if overlap > 0 else []
            # Overlap must not push the next window over budget on its own.
            while current and sum(len(s.split()) for s in current) + n > max_words:
                current = current[1:]
            words = sum(len(s.split()) for s in current)
        current.append(sentence)
        words += n
    if current:
        windows.append(current)
    return windows


# --- tables ------------------------------------------------------------------------------------


def split_table(markdown: str, max_words: int) -> list[str]:
    """Split a Markdown table into row groups, each repeating the header and separator rows."""
    lines = [line for line in markdown.splitlines() if line.strip()]
    if len(" ".join(lines).split()) <= max_words or len(lines) <= 3:
        return ["\n".join(lines)]
    header, body = lines[:2], lines[2:]
    header_words = len(" ".join(header).split())
    parts: list[str] = []
    group: list[str] = []
    words = header_words
    for row in body:
        n = len(row.split())
        if group and words + n > max_words:
            parts.append("\n".join(header + group))
            group, words = [], header_words
        group.append(row)
        words += n
    if group:
        parts.append("\n".join(header + group))
    return parts


# --- main entry --------------------------------------------------------------------------------


@dataclass
class _Section:
    path: list[tuple[int, str]] = field(default_factory=list)  # (level, title)

    def enter(self, level: int, title: str) -> None:
        self.path = [(lvl, t) for lvl, t in self.path if lvl < level] + [(level, title)]

    def label(self) -> str:
        return " > ".join(t for _, t in self.path)


def chunk_elements(
    elements: Iterable[Element], max_words: int = 220, overlap: int = 1
) -> list[Chunk]:
    chunks: list[Chunk] = []
    section = _Section()
    # Paragraphs of the current section waiting to be windowed: (sentence, page)
    pending: list[tuple[str, int | None]] = []

    def flush_text() -> None:
        if not pending:
            return
        sentences = [s for s, _ in pending]
        pages = [p for _, p in pending]
        # Map each windowed sentence back to its page via its position in `pending`.
        pos = 0
        windows = semantic_chunk(sentences, max_words, overlap)
        for window in windows:
            # Find the window's first sentence at or before pos (overlap steps back a little).
            start = _find_window_start(sentences, window, pos)
            end = start + len(window)
            window_pages = [p for p in pages[start:end] if p is not None]
            chunks.append(
                Chunk(
                    kind="text",
                    content=" ".join(window),
                    section_path=section.label(),
                    page_start=min(window_pages) if window_pages else None,
                    page_end=max(window_pages) if window_pages else None,
                )
            )
            pos = end
        pending.clear()

    # Whether the current heading has had any text under it yet. A heading followed directly by
    # another heading is context for it (a CV's "Company" then "Role", both often at the same
    # level), so it nests instead of being replaced and lost.
    has_body = True
    for el in elements:
        text = clean_text(el.text)
        if not text:
            continue
        if el.kind == "heading":
            flush_text()
            level = el.level
            if section.path and not has_body:
                level = max(level, section.path[-1][0] + 1)
            section.enter(level, text)
            has_body = False
            continue
        has_body = True
        if el.kind == "table":
            flush_text()
            for part in split_table(text, max_words):
                chunks.append(
                    Chunk(
                        kind="table",
                        content=part,
                        section_path=section.label(),
                        page_start=el.page,
                        page_end=el.page,
                    )
                )
        else:
            pending.extend((s, el.page) for s in split_sentences(text))
    flush_text()

    # Drop passages with almost no content (e.g. a logo OCR'd as one character). Rerankers can
    # score such fragments absurdly high, crowding real passages out of the answer context.
    chunks = [c for c in chunks if _content_chars(c.content) >= MIN_CONTENT_CHARS]
    chunks = _merge_tiny(chunks)
    for i, chunk in enumerate(chunks):
        chunk.index = i
    return chunks


MIN_CONTENT_CHARS = 4
TINY_WORDS = 8


def _is_label(text: str) -> bool:
    """A short name/title/date line ("Algoleap Technologies Pvt. Ltd.", "NDA · Signed 9 Dec
    2026"), as opposed to a short sentence ("Late payments incur 5% interest."), which carries its
    own meaning and stays a passage."""
    words = [w for w in re.findall(r"[^\W_]+", text)]
    if not words or len(text.split()) >= TINY_WORDS:
        return False
    capitalised = sum(w[0].isupper() or w[0].isdigit() for w in words)
    return capitalised / len(words) >= 0.6


def _merge_tiny(chunks: list[Chunk]) -> list[Chunk]:
    """Fold very short label passages ("Algoleap Technologies Pvt. Ltd.", "NDA · Signed 9 Dec")
    into the following text passage. Alone they carry a name but none of the facts about it, so
    a question about the name retrieves a passage that can't answer it."""
    out: list[Chunk] = []
    carry: Chunk | None = None
    for c in chunks:
        if carry is not None and c.kind == "text":
            path = c.section_path
            if carry.section_path and carry.section_path != path and carry.section_path not in path:
                path = f"{carry.section_path} > {path}" if path else carry.section_path
            pages = [p for p in (carry.page_start, carry.page_end, c.page_start, c.page_end) if p]
            c = Chunk("text", f"{carry.content}\n{c.content}", path,
                      min(pages) if pages else None, max(pages) if pages else None)
            carry = None
        elif carry is not None:
            out.append(carry)
            carry = None
        if c.kind == "text" and _is_label(c.content):
            carry = c
        else:
            out.append(c)
    if carry is not None:
        out.append(carry)
    return out


def _content_chars(text: str) -> int:
    return sum(ch.isalnum() for ch in text)


def _find_window_start(sentences: list[str], window: list[str], hint: int) -> int:
    lo = max(0, hint - len(window))
    for start in range(lo, len(sentences)):
        if sentences[start : start + len(window)] == window:
            return start
    return hint
