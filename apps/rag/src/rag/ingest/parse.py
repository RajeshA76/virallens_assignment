"""Docling parsing: PDF/DOCX/PPTX/HTML/MD -> ordered Elements with page numbers.

Docling does layout analysis (reading order, headings, page furniture), table-structure
recognition (tables come out as real rows/columns -> Markdown), and OCR for bitmap regions such as
scanned pages. Text-layer pages are read directly, so OCR only runs where it's needed.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from docling.datamodel.base_models import InputFormat
from docling.datamodel.pipeline_options import PdfPipelineOptions, RapidOcrOptions, TableFormerMode
from docling.document_converter import DocumentConverter, PdfFormatOption
from docling_core.types.doc import (
    DocItemLabel,
    DoclingDocument,
    PictureItem,
    SectionHeaderItem,
    TableItem,
    TextItem,
    TitleItem,
)

from rag.config import docling_artifacts_dir, get_settings
from rag.ingest.chunk import Element
from rag.ingest.formats import SUPPORTED_SUFFIXES

_SKIP_LABELS = {DocItemLabel.PAGE_HEADER, DocItemLabel.PAGE_FOOTER}


@lru_cache
def get_converter() -> DocumentConverter:
    pdf = PdfPipelineOptions()
    artifacts = docling_artifacts_dir()
    if artifacts.exists():
        pdf.artifacts_path = artifacts  # pre-downloaded layout/table/OCR models
    elif get_settings().offline:
        raise RuntimeError(f"OFFLINE=true but no Docling models in {artifacts}; "
                           "run scripts/download_models.py")
    pdf.do_ocr = True
    # Local OCR (PP-OCRv6 via RapidOCR) on torch, which is already installed for the embedders.
    pdf.ocr_options = RapidOcrOptions(backend="torch")
    pdf.do_table_structure = True
    pdf.table_structure_options.mode = TableFormerMode.ACCURATE
    pdf.table_structure_options.do_cell_matching = True
    return DocumentConverter(
        allowed_formats=[InputFormat.PDF, InputFormat.DOCX, InputFormat.PPTX,
                         InputFormat.HTML, InputFormat.MD],
        format_options={InputFormat.PDF: PdfFormatOption(pipeline_options=pdf)},
    )


def _page(item) -> int | None:
    prov = getattr(item, "prov", None)
    return prov[0].page_no if prov else None


FOOTNOTES_HEADING = "Footnotes"


def docling_to_elements(doc: DoclingDocument) -> list[Element]:
    elements: list[Element] = []
    # Footnotes sit at the bottom of a page, inside whatever section happens to be open there
    # (a paper's author-contribution notes land in "Abstract"). Keep their text and pages, but
    # gather them under their own heading so a citation never labels them with the wrong section.
    footnotes: list[Element] = []
    for item, _depth in doc.iterate_items():
        label = getattr(item, "label", None)
        if label in _SKIP_LABELS:
            continue
        page = _page(item)
        if label == DocItemLabel.FOOTNOTE and isinstance(item, TextItem):
            footnotes.append(Element("text", item.text, page))
            continue
        if isinstance(item, TitleItem):
            elements.append(Element("heading", item.text, page, level=0))
        elif isinstance(item, SectionHeaderItem):
            elements.append(Element("heading", item.text, page, level=max(1, item.level)))
        elif isinstance(item, TableItem):
            md = item.export_to_markdown(doc=doc)
            caption = item.caption_text(doc)
            if caption:
                md = f"{caption}\n\n{md}"
            elements.append(Element("table", md, page))
        elif isinstance(item, PictureItem):
            caption = item.caption_text(doc)
            if caption:
                elements.append(Element("text", f"[Figure] {caption}", page))
        elif isinstance(item, TextItem):
            if label == DocItemLabel.CAPTION:
                continue  # already attached to its table/figure
            elements.append(Element("text", item.text, page))
    # One "Footnotes" heading per page: a heading closes the passage before it, so notes from
    # different pages never merge into one passage cited as "pp. 1-8".
    page = object()
    for note in footnotes:
        if note.page != page:
            page = note.page
            elements.append(Element("heading", FOOTNOTES_HEADING, page, level=1))
        elements.append(note)
    return elements


def parse_document(path: Path) -> tuple[list[Element], int]:
    if path.suffix.lower() not in SUPPORTED_SUFFIXES:
        raise ValueError(f"Unsupported file type: {path.suffix}")
    result = get_converter().convert(path)
    doc = result.document
    return docling_to_elements(doc), doc.num_pages()
