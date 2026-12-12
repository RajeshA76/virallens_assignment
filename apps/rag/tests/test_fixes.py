"""Citations only ever show document text that backs a visible claim; requested lengths are
honoured; footnotes are not filed under whatever section was open on their page."""

import json

from docling_core.types.doc import DocItemLabel, DoclingDocument

from rag.generate.answer import build_result, count_sentences
from rag.generate.prompts import requested_length, user_prompt
from rag.ingest.chunk import chunk_elements
from rag.ingest.parse import FOOTNOTES_HEADING, docling_to_elements
from rag.retrieve.types import Candidate

PASSAGE = Candidate("c1", "d1", "paper.pdf", 1, "text", "Abstract", 1, 1,
                    "We propose a new simple network architecture, the Transformer.")
OTHER = Candidate("c2", "d1", "paper.pdf", 1, "text", "2 Background", 2, 2,
                  "Self-attention is an attention mechanism relating different positions.")
OUTLINE = Candidate("c1", "d1", "paper.pdf", 1, "text", "Outline", 1, 15,
                    "Sections of this document: Abstract; 2 Background.", citable=False)


def model(answer, citations):
    return json.dumps({"answer": answer, "citations": citations})


def test_outline_is_never_cited():
    res = build_result(
        model("It proposes the Transformer [1]. It has a background section [2].",
              [{"source": 1, "quote": "We propose a new simple network architecture"},
               {"source": 2, "quote": "Sections of this document: Abstract"}]),
        [PASSAGE, OUTLINE],
    )
    assert res.status == "answered"
    assert [c.marker for c in res.citations] == [1]
    assert "[2]" not in res.answer


def test_outline_only_answer_is_refused():
    res = build_result(
        model("It has a background section [1].", [{"source": 1, "quote": "Sections of this document"}]),
        [OUTLINE],
    )
    assert res.status == "not_found"


def test_unreferenced_citation_is_dropped():
    res = build_result(
        model("It proposes the Transformer [1].",
              [{"source": 1, "quote": "We propose a new simple network architecture"},
               {"source": 2, "quote": "Self-attention is an attention mechanism"}]),
        [PASSAGE, OTHER],
    )
    assert [c.marker for c in res.citations] == [1]


def test_answer_without_markers_keeps_all_citations():
    res = build_result(
        model("It proposes the Transformer.",
              [{"source": 1, "quote": "We propose a new simple network architecture"},
               {"source": 2, "quote": "Self-attention is an attention mechanism"}]),
        [PASSAGE, OTHER],
    )
    assert [c.marker for c in res.citations] == [1, 2] and res.answer.endswith("[1][2]")


def test_requested_length():
    assert requested_length("describe this pdf in two sentences?").count == 2
    assert requested_length("give 3 bullet points").unit == "bullet"
    assert requested_length("is there a line about fees?") is None
    assert requested_length("what is the architecture used?") is None


def test_prompt_carries_requested_length():
    assert "exactly 2 sentences" in user_prompt("summarize in two sentences", [PASSAGE], overview=True)
    assert "3-5 sentences" in user_prompt("summarize this", [PASSAGE], overview=True)
    assert "exactly 1 sentence" in user_prompt("what is it, in one sentence?", [PASSAGE])


def test_count_sentences_ignores_markers_and_abbreviations():
    assert count_sentences("A is B [1]. C is D [2].") == 2
    assert count_sentences("Vaswani et al. In 2017 they proposed it [1].") == 1
    assert count_sentences("Late fees are 1.5% per month.") == 1


def test_footnotes_get_their_own_section():
    doc = DoclingDocument(name="t")
    doc.add_heading("Abstract", level=1)
    doc.add_text(label=DocItemLabel.TEXT, text="We propose the Transformer, a new architecture.")
    doc.add_text(label=DocItemLabel.FOOTNOTE, text="Ashish, with Illia, designed the first models.")
    doc.add_heading("1 Introduction", level=1)
    doc.add_text(label=DocItemLabel.TEXT, text="Recurrent networks have been the standard approach.")

    chunks = chunk_elements(docling_to_elements(doc))
    by_text = {c.content: c.section_path for c in chunks}
    assert by_text["Ashish, with Illia, designed the first models."] == FOOTNOTES_HEADING
    assert by_text["We propose the Transformer, a new architecture."] == "Abstract"


# --- presentation: JSON leftovers, pasted quotes ------------------------------------------------

from rag.generate.answer import pasted_quotes, presentation_problems  # noqa: E402

LONG = Candidate("c3", "d1", "paper.pdf", 1, "text", "1 Introduction", 2, 2,
                 "The Transformer allows for significantly more parallelization and can reach a new "
                 "state of the art in translation quality after being trained for as little as "
                 "twelve hours on eight P100 GPUs.")
LONG_QUOTE = LONG.content


def test_json_leftovers_are_stripped():
    res = build_result(
        model("It trains fast [1].'}\"citations\": ",
              [{"source": 1, "quote": "trained for as little as twelve hours"}]),
        [LONG],
    )
    assert res.status == "answered"
    assert "}" not in res.answer and "citations" not in res.answer


def test_braces_kept_when_the_document_uses_them():
    code = Candidate("c4", "d2", "api.md", 1, "text", "Config", 1, 1,
                     'Set the body to {"retries": 3} to retry three times.')
    res = build_result(
        model('Send {"retries": 3} to retry [1].', [{"source": 1, "quote": 'Set the body to {"retries": 3}'}]),
        [code],
    )
    assert '{"retries": 3}' in res.answer


def test_pasted_quote_is_a_presentation_problem():
    res = build_result(
        model(f"As stated: '{LONG_QUOTE}' [1]", [{"source": 1, "quote": LONG_QUOTE}]),
        [LONG],
    )
    assert res.status == "answered" and pasted_quotes(res)
    assert presentation_problems(res, "what is it?")


def test_own_words_answer_has_no_problems():
    res = build_result(
        model("It trains in twelve hours on eight GPUs [1].", [{"source": 1, "quote": LONG_QUOTE}]),
        [LONG],
    )
    assert not pasted_quotes(res)
    assert presentation_problems(res, "how fast does it train, in one sentence?") == []


def test_long_answer_is_a_presentation_problem():
    res = build_result(
        model("It is fast [1]. It is parallel [1]. It is good [1].", [{"source": 1, "quote": LONG_QUOTE}]),
        [LONG],
    )
    assert presentation_problems(res, "in two sentences?")
    assert presentation_problems(res, "what is it?") == []


def test_footnotes_split_by_page():
    from docling_core.types.doc import BoundingBox, ProvenanceItem, Size

    def prov(page):
        return ProvenanceItem(page_no=page, bbox=BoundingBox(l=0, t=0, r=1, b=1), charspan=(0, 1))

    doc = DoclingDocument(name="t")
    for page in (1, 8):
        doc.add_page(page_no=page, size=Size(width=100, height=100))
    doc.add_heading("Abstract", level=1, prov=prov(1))
    doc.add_text(label=DocItemLabel.TEXT, text="We propose the Transformer, a new architecture.", prov=prov(1))
    doc.add_text(label=DocItemLabel.FOOTNOTE, text="Equal contribution, listing order is random.", prov=prov(1))
    doc.add_text(label=DocItemLabel.FOOTNOTE, text="Code is available on the project website.", prov=prov(8))

    notes = [c for c in chunk_elements(docling_to_elements(doc)) if c.section_path == FOOTNOTES_HEADING]
    assert [(c.page_start, c.page_end) for c in notes] == [(1, 1), (8, 8)]
