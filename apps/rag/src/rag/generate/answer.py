"""Question -> grounded answer with verified citations.

"A wrong answer is worse than no answer", so there are three places we refuse:
  1. retrieval found nothing relevant enough (reranker score below threshold) -> no LLM call;
  2. the model itself says the sources don't contain the answer;
  3. none of the model's citations can be found in the cited chunk, or the answer states a number
     that appears in none of the verified sources.
"""

from __future__ import annotations

import html
import json
import logging
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from typing import Literal

from rag.config import get_settings
from rag.generate.injection import looks_like_injection
from rag.generate.llm import complete
from rag.ingest.chunk import table_to_text
from rag.generate.prompts import NOT_FOUND, SYSTEM_PROMPT, requested_length, user_prompt
from rag.retrieve.overview import is_overview_question, overview_sources, whole_documents
from rag.retrieve.search import search
from rag.retrieve.types import Candidate, DocRef

log = logging.getLogger(__name__)


@dataclass
class Citation:
    marker: int
    chunk_id: str
    document_id: str
    document_name: str
    version: int
    page_start: int | None
    page_end: int | None
    section_path: str
    quote: str


@dataclass
class AnswerResult:
    status: Literal["answered", "not_found"]
    answer: str
    citations: list[Citation] = field(default_factory=list)
    # Why we refused, for logs/evals (never contains document text).
    reason: str | None = None
    # For a rejected model answer: what to tell the model when asking it again. May quote the
    # model's own wrong values, so it goes to the LLM only: never logged, never returned.
    retry_hint: str | None = None

    def to_dict(self) -> dict:
        data = asdict(self)
        data.pop("retry_hint")
        return data


def not_found(reason: str, retry_hint: str | None = None) -> AnswerResult:
    return AnswerResult(status="not_found", answer=NOT_FOUND, reason=reason, retry_hint=retry_hint)


# --- parsing the model output ------------------------------------------------------------------


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def parse_model_json(text: str) -> dict | None:
    # Reasoning models (e.g. Qwen3) may emit <think>...</think> first; it can contain braces.
    text = _THINK.sub("", text).strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        return None
    try:
        data = json.loads(text[start : end + 1])
    except json.JSONDecodeError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("answer"), str):
        return None
    if not isinstance(data.get("citations", []), list):
        return None
    return data


# --- citation verification ---------------------------------------------------------------------

_QUOTES = str.maketrans({"‘": "'", "’": "'", "“": '"', "”": '"',
                         "–": "-", "—": "-", "|": " "})
_TOKEN = re.compile(r"[a-z0-9]+(?:[.,][0-9]+)*")
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
# Values that must be copied character for character: emails, web addresses and paths, and
# codes mixing letters and digits (IDs, usernames, invoice numbers). A model can assemble a
# plausible one from pieces of the source ("github.com/rajesha76" + "@gmail.com").
_EXACT_VALUE = re.compile(
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+"  # email
    r"|(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}(?:/[\w./%-]*)?"  # domain / URL
    r"|\b(?=[\w-]*[a-z])(?=[\w-]*\d)[\w-]{3,}\b",  # letters+digits code
    re.IGNORECASE,
)


# Plain-language number words ("2nd", "10x", "24h", "5yrs") aren't identifiers; numbers in them
# are already checked by the unsupported-number rule.
_NOT_A_CODE = re.compile(r"\d+(?:st|nd|rd|th|x|h|hrs?|m|min|s|k|kb|mb|gb|tb|yrs?|d|pm|am)", re.IGNORECASE)


def exact_values(text: str) -> set[str]:
    return {
        v.lower().rstrip(".,/") for v in _EXACT_VALUE.findall(text) if not _NOT_A_CODE.fullmatch(v)
    }
_MARKER = re.compile(r"\[(\d+)\]")


def normalize(text: str) -> str:
    text = unicodedata.normalize("NFKC", html.unescape(text)).lower().translate(_QUOTES)
    text = re.sub(r"[-]{2,}", " ", text)  # markdown table separators
    return re.sub(r"\s+", " ", text).strip()


def _numbers(text: str) -> set[str]:
    return {n.replace(",", "").rstrip(".") for n in _NUMBER.findall(text)}


def quote_supported(quote: str, chunk_text: str, kind: str = "text") -> bool:
    """The quote must appear in the chunk: as an exact (normalised) substring, or, for tables
    only, with nearly all words and every number present (models re-flow table cells). Quotes of
    instruction-like text are never accepted as evidence."""
    if looks_like_injection(quote):
        return False
    q, c = normalize(quote), normalize(chunk_text)
    if len(q) < 3:
        return False
    if q.strip(" .\"'") in c:
        return True
    if kind != "table":
        return False
    # Tables: models re-flow cells ("Plan: Premium; Monthly fee: $2,500"), so match row by row.
    # Every number in the quote must come from ONE row: a quote pairing one row's label with
    # another row's value is rejected.
    q_tokens = _TOKEN.findall(q)
    if len(q_tokens) < 2:
        return False
    for row in table_to_text(chunk_text).splitlines():
        r = normalize(row)
        if q.strip(" .\"'") in r:
            return True
        row_tokens = set(_TOKEN.findall(r))
        overlap = sum(t in row_tokens for t in q_tokens) / len(q_tokens)
        if overlap >= 0.9 and _numbers(q) <= _numbers(r):
            return True
    return False


_FRAGMENT_SPLIT = re.compile(r"\n+|(?<=[.!?;])\s+(?=[A-Z0-9\"'(])")


def verified_quote(quote: str, src: Candidate) -> str | None:
    """The part of a quote that really is in the source, or None.

    A whole quote that matches is returned as is. Otherwise the quote is checked sentence by
    sentence (small models copy long passages but corrupt a digit or two on the way:
    "Mar 2026" -> "Mar 2: 2026"); only the sentences that match exactly are kept, so the user
    never sees a quote the document doesn't contain."""

    # The prompt HTML-escapes source text, so the model may copy "&gt;" for ">". Headings are
    # shown to it as "[A > B]".
    quote = html.unescape(quote).strip().strip("[]").strip()

    def ok(text: str) -> bool:
        return quote_supported(text, src.content, src.kind) or quote_supported(text, src.section_path)

    if ok(quote):
        return quote
    # Grow runs of adjacent fragments while they still match, so splitting at an abbreviation
    # ("Pvt. Ltd.") doesn't lose anything; a run that matches and says something is kept.
    kept: list[str] = []
    run = ""
    for frag in (f.strip() for f in _FRAGMENT_SPLIT.split(quote)):
        if not frag:
            continue
        if run and ok(f"{run} {frag}"):
            run = f"{run} {frag}"
            continue
        if run and _content_words(run) >= 3:
            kept.append(run)
        run = frag if ok(frag) else ""
    if run and _content_words(run) >= 3:
        kept.append(run)
    return " … ".join(kept) if kept else None


def _content_words(text: str) -> int:
    return len(_TOKEN.findall(normalize(text)))


def repair_numbers(answer: str, evidence: str) -> str:
    """Small models sometimes copy a number with a stray separator ("20%" -> "2.0%"). A number
    not in the evidence whose digits equal exactly one evidence number's digits is restored to
    the document's form. Anything else is left alone, for the unsupported-number check to refuse."""
    by_digits: dict[str, set[str]] = {}
    for n in _NUMBER.findall(evidence):
        by_digits.setdefault(re.sub(r"\D", "", n), set()).add(n.rstrip(".,"))
    known = _numbers(evidence)

    def fix(m: re.Match[str]) -> str:
        n = m.group(0)
        if n.replace(",", "").rstrip(".") in known:
            return n
        same = by_digits.get(re.sub(r"\D", "", n), set())
        return next(iter(same)) if len(same) == 1 else n

    return _NUMBER.sub(fix, answer)


def build_result(raw: str, sources: list[Candidate]) -> AnswerResult:
    data = parse_model_json(raw)
    if data is None:
        return not_found("unparseable_model_output", "Reply with the JSON object only, in the required format.")
    answer = data["answer"].strip()
    if not answer or NOT_FOUND.lower().rstrip(".") in answer.lower():
        return not_found("model_not_found")

    citations: list[Citation] = []
    for item in data.get("citations", []):
        if not isinstance(item, dict):
            continue
        try:
            n = int(item.get("source"))
        except (TypeError, ValueError):
            continue
        if not 1 <= n <= len(sources):
            continue
        src = sources[n - 1]
        if not src.citable:
            continue  # our own outline text, not the user's document
        # Headings are document text too: a quote may come from the section path
        # ("Egrove Systems Pvt. Ltd. > Backend Developer") or the passage itself.
        quote = verified_quote(str(item.get("quote", "")).strip(), src)
        if quote is None:
            continue
        citations.append(
            Citation(
                marker=n,
                chunk_id=src.chunk_id,
                document_id=src.document_id,
                document_name=src.document_name,
                version=src.version,
                page_start=src.page_start,
                page_end=src.page_end,
                section_path=src.section_path,
                quote=quote,
            )
        )

    if not citations:
        return not_found(
            "no_verified_citation",
            "None of your quotes appear word for word in the source you cited. Copy each quote "
            "exactly, character for character, from that source's text.",
        )

    verified = {c.marker for c in citations}
    # Drop [n] markers that point at sources whose quote we couldn't verify.
    answer = _MARKER.sub(lambda m: m.group(0) if int(m.group(1)) in verified else "", answer)
    answer = re.sub(r"\s+([.,;:])", r"\1", re.sub(r"[ \t]{2,}", " ", answer)).strip()
    answer = strip_json_leftovers(answer, sources)

    # A citation must back something the answer says. When the answer marks some sources but
    # not others, a source it never points at supports no visible claim: drop it, so every card
    # the user sees belongs to a marker. (An answer with no markers at all is handled below.)
    referenced = {int(m) for m in _MARKER.findall(answer)} & verified
    if referenced:
        citations = [c for c in citations if c.marker in referenced]
        verified = referenced

    # Every number in the answer must appear in a verified source.
    evidence = " ".join(f"{sources[m - 1].section_path} {sources[m - 1].content}" for m in verified)
    answer = repair_numbers(answer, normalize(evidence))
    unsupported = _numbers(_MARKER.sub("", answer)) - _numbers(normalize(evidence))
    if unsupported:
        return not_found(
            "unsupported_number",
            f"These numbers in your answer do not appear in your cited sources: {', '.join(sorted(unsupported))}. "
            "Copy every number exactly as the source writes it.",
        )
    # Every email, link or code in the answer must appear verbatim in a verified source.
    evidence_text = normalize(evidence)
    invented = [v for v in exact_values(_MARKER.sub("", answer)) if v not in evidence_text]
    if invented:
        return not_found(
            "unsupported_value",
            f"These values in your answer do not appear in your cited sources: {', '.join(sorted(invented))}. "
            "Do not build emails, links or codes from pieces; copy the exact value the source "
            "contains, character for character.",
        )

    # One citation per source marker, first verified quote wins.
    unique: dict[int, Citation] = {}
    for c in citations:
        unique.setdefault(c.marker, c)
    # Small models often cite in the JSON but leave the [n] markers out of the text.
    if not _MARKER.search(answer):
        answer = answer.rstrip() + " " + "".join(f"[{m}]" for m in sorted(unique))
    return AnswerResult(status="answered", answer=answer, citations=list(unique.values()))


# --- presentation ------------------------------------------------------------------------------

# Small models sometimes spill their JSON into the answer text ('...positions.'}  or
# '"quote": "...'). Keys are always removed; braces only when no source contains any (a code
# or formula document may really use them).
_JSON_KEY_STRICT = re.compile(r'["\'](?:answer|citations|source|quote)["\']\s*:\s*', re.IGNORECASE)


def strip_json_leftovers(answer: str, sources: list[Candidate]) -> str:
    out = _JSON_KEY_STRICT.sub("", answer)
    if not any(ch in c.content for c in sources for ch in "{}"):
        out = re.sub(r"[{}]", "", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    return re.sub(r"\s+([.,;:])", r"\1", out).strip()


# A quote this long copied into the answer means the model pasted its evidence instead of
# answering; the quote is already on the citation card.
PASTED_QUOTE_WORDS = 12


def pasted_quotes(result: AnswerResult) -> bool:
    text = normalize(_MARKER.sub("", result.answer))
    for c in result.citations:
        for part in c.quote.split(" … "):
            q = normalize(part).strip(" .,;:\"'")
            if len(q.split()) >= PASTED_QUOTE_WORDS and q in text:
                return True
    return False


def presentation_problems(result: AnswerResult, question: str) -> list[str]:
    """What makes a verified answer hard to read, phrased as instructions for a rewrite."""
    if result.status != "answered":
        return []
    problems = []
    if pasted_quotes(result):
        problems.append("It copies whole quotes into the answer text. Answer in your own words; "
                        "the exact quotes belong only in \"citations\".")
    length = requested_length(question)
    if length and length.unit == "sentence" and count_sentences(result.answer) > length.count:
        problems.append(f"It is longer than the {length.phrase()} the question asks for. Use "
                        f"exactly {length.phrase()}, keeping only the most important points.")
    return problems


# --- requested length ---------------------------------------------------------------------------

# Sentence ends: punctuation, then a capital/digit/quote. Not after common abbreviations or
# initials ("e.g. The", "et al. In", "J. Smith"), which would otherwise inflate the count.
_SENTENCE_END = re.compile(r"(?<!\be\.g)(?<!\bi\.e)(?<!\bal)(?<!\bvs)(?<!\b[A-Z])[.!?](?=\s+[\"'(A-Z0-9]|\s*$)")


def count_sentences(answer: str) -> int:
    text = _MARKER.sub("", answer).strip()
    return len([p for p in _SENTENCE_END.split(text) if p.strip(" .!?\n")])


# --- entry point -------------------------------------------------------------------------------


def answer_question(user_id: str, question: str, docs: list[DocRef]) -> AnswerResult:
    s = get_settings()
    question = question.strip()
    if not question:
        raise ValueError("Question must not be empty")

    if not docs:
        return not_found("no_documents")

    overview = is_overview_question(question)
    if overview:
        sources = overview_sources(user_id, docs, s.overview_k)
        if not sources:
            return not_found("no_documents_matched")
    else:
        sources = search(user_id, question, docs, limit=s.context_k)
        if not sources:
            return not_found("no_documents_matched")
        top = sources[0].scores.get("rerank", 0.0)
        if top >= s.min_rerank_score:
            # Only passages that cleared the relevance floor go to the LLM: near-zero ones are
            # noise that small local models in particular get distracted by.
            sources = [c for c in sources if c.scores.get("rerank", 0.0) >= s.min_source_score]
        else:
            # Questions spanning a whole document ("which companies has he worked for?") match no
            # single passage well. If the documents are short enough to read in full, do that;
            # quote verification still guards the answer. Otherwise refuse.
            whole = whole_documents(user_id, docs, s.whole_doc_max_words)
            if whole is None:
                log.info("refusing: top rerank score %.3f below threshold", top)
                return not_found("low_retrieval_score")
            sources = whole

    prompt = user_prompt(question, sources, overview=overview)
    raw = complete(SYSTEM_PROMPT, prompt)
    result = build_result(raw, sources)
    # A rejected answer (invented value, misquoted source) gets one second attempt with the
    # reason. The model's own "not found" is respected and never retried. The retry passes
    # the same checks, so it can only turn a refusal into a verified answer.
    for _ in range(s.answer_retries):
        if result.retry_hint is None:
            break
        log.info("retrying rejected answer: %s", result.reason)
        retry = (
            f"{prompt}\n\nYour previous reply was:\n{raw}\n\nIt was rejected: {result.retry_hint} "
            "Answer the question again, or reply that you couldn't find it if the sources don't say."
        )
        raw = complete(SYSTEM_PROMPT, retry)
        result = build_result(raw, sources)

    # A verified answer that's hard to read (whole quotes pasted in, longer than the question
    # asked) gets one rewrite. The rewrite must pass every check again and have fewer problems;
    # otherwise the original stands: a clumsy correct answer beats a refusal.
    problems = presentation_problems(result, question)
    if problems:
        log.info("rewriting answer: %d presentation problem(s)", len(problems))
        retry = (
            f"{prompt}\n\nYour previous reply was:\n{raw}\n\nRewrite it. "
            + " ".join(problems)
            + " Keep the same facts, [n] markers and exact citation quotes."
        )
        rewrite = build_result(complete(SYSTEM_PROMPT, retry), sources)
        if rewrite.status == "answered" and len(presentation_problems(rewrite, question)) < len(problems):
            result = rewrite
    return result
