"""PDF metadata extraction for NameY.

Pulls Author / Year / Title / Journal from a PDF using, in order of
preference: embedded XMP metadata, the PDF document-info dictionary, and a
DOI scraped from the page text (which a CrossRef lookup can then resolve).
"""
from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET

from pypdf import PdfReader

# pypdf is chatty about slightly malformed PDFs; keep the console quiet.
logging.getLogger("pypdf").setLevel(logging.ERROR)

DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>&)\]}]+", re.IGNORECASE)
YEAR_RE = re.compile(r"(?:19|20)\d{2}")
_TAG_RE = re.compile(r"<[^>]+>")
_TRAILING_JUNK = ".,;:"


@dataclass
class PaperMetadata:
    """The four fields NameY cares about, plus provenance."""

    authors: list = field(default_factory=list)
    year: str = ""
    title: str = ""
    journal: str = ""
    doi: str = ""
    source: str = "none"   # crossref | embedded | none
    note: str = ""         # human-readable status or error

    def is_empty(self) -> bool:
        return not (self.authors or self.year or self.title or self.journal)


def _clean(text: str) -> str:
    if not text:
        return ""
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def clean_doi(doi: str) -> str:
    doi = (doi or "").strip()
    # Pull the canonical DOI out of a URL or a 'doi:' prefix if present
    # (e.g. https://doi.org/10.1029/... -> 10.1029/...).
    match = DOI_RE.search(doi)
    if match:
        doi = match.group(0)
    doi = doi.rstrip(_TRAILING_JUNK)
    for tail in (".pdf", ".xml", ".html"):
        if doi.lower().endswith(tail):
            doi = doi[: -len(tail)]
    return doi.strip()


def _read_xmp_xml(reader: PdfReader):
    """Return the raw XMP packet bytes, or None."""
    try:
        root = reader.trailer["/Root"]
        meta = root.get("/Metadata")
        if meta is None:
            return None
        return meta.get_object().get_data()
    except Exception:
        return None


def _parse_xmp(xml_bytes) -> dict:
    """Parse Dublin Core + PRISM fields out of an XMP packet."""
    out = {"title": "", "authors": [], "journal": "", "doi": "", "date": ""}
    if not xml_bytes:
        return out
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return out

    def first_text(elements):
        for el in elements:
            if el.text and el.text.strip():
                return el.text.strip()
        return ""

    def all_texts(elements):
        return [el.text.strip() for el in elements if el.text and el.text.strip()]

    # Title: dc:title -> rdf:Alt/rdf:li, or a plain text element.
    title = first_text(root.findall(".//{*}title//{*}li"))
    if not title:
        title = first_text(root.findall(".//{*}title"))
    out["title"] = _clean(title)

    # Authors: dc:creator -> rdf:Seq/rdf:li.
    authors = all_texts(root.findall(".//{*}creator//{*}li"))
    if not authors:
        plain = first_text(root.findall(".//{*}creator"))
        if plain:
            authors = [plain]
    out["authors"] = [_clean(a) for a in authors if _clean(a)]

    # PRISM fields (element form).
    out["journal"] = _clean(first_text(root.findall(".//{*}publicationName")))
    out["doi"] = clean_doi(first_text(root.findall(".//{*}doi")))
    date = first_text(root.findall(".//{*}coverDate"))
    if not date:
        date = first_text(root.findall(".//{*}publicationDate"))
    out["date"] = date

    # Some publishers store PRISM values as attributes on rdf:Description.
    for el in root.iter():
        for key, value in el.attrib.items():
            local = key.rsplit("}", 1)[-1].lower()
            value = (value or "").strip()
            if not value:
                continue
            if local == "publicationname" and not out["journal"]:
                out["journal"] = _clean(value)
            elif local == "doi" and not out["doi"]:
                out["doi"] = clean_doi(value)
            elif local == "coverdate" and not out["date"]:
                out["date"] = value
    return out


def _parse_docinfo(reader: PdfReader) -> dict:
    """Fallback metadata from the PDF /Info dictionary."""
    out = {"title": "", "author": "", "year": ""}
    try:
        info = reader.metadata
    except Exception:
        info = None
    if not info:
        return out
    try:
        if info.title:
            out["title"] = _clean(str(info.title))
    except Exception:
        pass
    try:
        if info.author:
            out["author"] = _clean(str(info.author))
    except Exception:
        pass
    try:
        raw = info.get("/CreationDate")
        if raw:
            match = YEAR_RE.search(str(raw))
            if match:
                out["year"] = match.group(0)
    except Exception:
        pass
    return out


def _doi_from_text(reader: PdfReader, max_pages: int = 4) -> str:
    pages = min(max_pages, len(reader.pages))
    for i in range(pages):
        try:
            text = reader.pages[i].extract_text() or ""
        except Exception:
            continue
        match = DOI_RE.search(text)
        if match:
            return clean_doi(match.group(0))
    return ""


def _title_from_ocr(text: str) -> str:
    """Best-effort guess at a paper title from OCR'd first-page text.

    Academic titles tend to be among the first substantial lines: several
    words long, not an all-caps header, not an e-mail or DOI. This is a
    heuristic and may be wrong, so the caller marks the source as 'ocr'.
    """
    candidates = []
    for line in text.splitlines()[:12]:
        line = _clean(line)
        if not line or len(line) < 12:
            continue
        low = line.lower()
        if "@" in line or low.startswith("doi") or DOI_RE.search(line):
            continue
        words = line.split()
        if len(words) < 3 or len(words) > 30:
            continue
        if line.isupper() and len(words) < 5:
            continue
        candidates.append(line)
    return candidates[0] if candidates else ""


def extract_local(path, use_ocr: bool = False) -> PaperMetadata:
    """Read everything obtainable from the PDF itself (no network).

    If `use_ocr` is set and the PDF has no readable text layer, the first
    pages are OCR'd so that a DOI (and, as a fallback, a rough title) can
    still be recovered. OCR requires the optional dependencies; when they
    are missing this simply behaves as if `use_ocr` were False.
    """
    path = Path(path)
    meta = PaperMetadata()
    try:
        reader = PdfReader(str(path))
    except Exception as exc:
        meta.note = f"Could not open PDF ({exc.__class__.__name__})"
        return meta

    if reader.is_encrypted:
        try:
            reader.decrypt("")
        except Exception:
            meta.note = "PDF is password protected"
            return meta

    xmp = _parse_xmp(_read_xmp_xml(reader))
    doc = _parse_docinfo(reader)

    meta.title = xmp["title"] or doc["title"]
    meta.authors = xmp["authors"] or ([doc["author"]] if doc["author"] else [])
    meta.journal = xmp["journal"]
    meta.doi = xmp["doi"]

    if xmp["date"]:
        match = YEAR_RE.search(xmp["date"])
        if match:
            meta.year = match.group(0)
    if not meta.year:
        meta.year = doc["year"]  # PDF creation year, last resort

    if not meta.doi:
        meta.doi = _doi_from_text(reader)

    if not meta.is_empty() or meta.doi:
        meta.source = "embedded"
    else:
        meta.source = "none"
        meta.note = meta.note or "No embedded metadata or DOI found"

    # OCR fallback: only for PDFs that have nothing readable to begin with.
    if use_ocr and not meta.doi and meta.is_empty():
        try:
            import ocr
        except Exception:
            ocr = None
        if ocr is not None and ocr.is_available() and not ocr.has_text_layer(path):
            ocr_text = ocr.ocr_pdf(path)
            if ocr_text:
                match = DOI_RE.search(ocr_text)
                if match:
                    meta.doi = clean_doi(match.group(0))
                if not meta.title:
                    meta.title = _title_from_ocr(ocr_text)
                if not meta.year:
                    ymatch = YEAR_RE.search(ocr_text)
                    if ymatch:
                        meta.year = ymatch.group(0)
                if meta.doi or not meta.is_empty():
                    meta.source = "ocr"
                    meta.note = "Recovered by OCR; please double-check"
    return meta


def merge(primary: PaperMetadata, fallback: PaperMetadata) -> PaperMetadata:
    """Combine two results; non-empty fields of `primary` win."""
    return PaperMetadata(
        authors=primary.authors or fallback.authors,
        year=primary.year or fallback.year,
        title=primary.title or fallback.title,
        journal=primary.journal or fallback.journal,
        doi=primary.doi or fallback.doi,
        source=primary.source,
        note=primary.note or fallback.note,
    )
