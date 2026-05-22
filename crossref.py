"""CrossRef metadata source for NameY.

Uses only the Python standard library so the app has no network dependency
beyond what ships with Python. CrossRef is free and needs no API key; supplying
a contact email simply routes you through their faster "polite pool".

CrossRef can resolve a paper either by DOI or by a title search.
"""
from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request

from metadata import PaperMetadata, clean_doi

_TAG_RE = re.compile(r"<[^>]+>")
_WORD_RE = re.compile(r"[a-z0-9]+")
_API = "https://api.crossref.org/works"


def _clean(text: str) -> str:
    if not text:
        return ""
    return html.unescape(_TAG_RE.sub("", text)).strip()


def _agent(mailto: str) -> str:
    return f"NameY/1.0 (mailto:{mailto})" if mailto else "NameY/1.0 PDF-renamer"


def _get(url: str, mailto: str, timeout: int):
    request = urllib.request.Request(
        url, headers={"User-Agent": _agent(mailto), "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _message_to_meta(message: dict) -> PaperMetadata:
    """Turn a CrossRef 'message' (a single work) into PaperMetadata."""
    authors = []
    for entry in message.get("author", []) or []:
        family = (entry.get("family") or entry.get("name") or "").strip()
        if family:
            authors.append(family)

    titles = message.get("title") or []
    title = _clean(titles[0]) if titles else ""

    containers = message.get("container-title") or []
    journal = _clean(containers[0]) if containers else ""

    year = ""
    for key in ("issued", "published", "published-print", "published-online"):
        parts = (message.get(key) or {}).get("date-parts") or []
        if parts and parts[0] and parts[0][0]:
            year = str(parts[0][0])
            break

    return PaperMetadata(
        authors=authors,
        year=year,
        title=title,
        journal=journal,
        doi=clean_doi(message.get("DOI") or ""),
        source="crossref",
    )


def lookup_doi(doi: str, mailto: str = "", timeout: int = 20) -> PaperMetadata:
    """Resolve a DOI through the CrossRef REST API.

    Returns a PaperMetadata with source='crossref'. Raises on network or
    HTTP errors so the caller can fall back to embedded metadata.
    """
    doi = clean_doi(doi)
    if not doi:
        raise ValueError("empty DOI")
    url = _API + "/" + urllib.parse.quote(doi, safe="")
    payload = _get(url, mailto, timeout)
    return _message_to_meta(payload.get("message", {}) or {})


def _tokens(text: str) -> set:
    return set(_WORD_RE.findall((text or "").lower()))


def _title_similar(query: str, found: str) -> bool:
    """Loose check that two titles describe the same paper."""
    q, f = _tokens(query), _tokens(found)
    if not q or not f:
        return False
    return len(q & f) / len(q) >= 0.6


def search_title(title: str, year: str = "", mailto: str = "",
                  timeout: int = 20) -> PaperMetadata:
    """Find a paper by title through CrossRef.

    Returns a populated PaperMetadata on a confident match, or an empty one
    when nothing matched well enough. Raises on network/HTTP errors.
    """
    title = (title or "").strip()
    if len(title) < 6:
        return PaperMetadata()

    params = {"query.bibliographic": title, "rows": "5"}
    url = _API + "?" + urllib.parse.urlencode(params)
    payload = _get(url, mailto, timeout)
    items = (payload.get("message", {}) or {}).get("items", []) or []

    for item in items:
        meta = _message_to_meta(item)
        if not _title_similar(title, meta.title):
            continue
        if year and meta.year and abs(int(meta.year or 0) - int(year or 0)) > 1:
            continue
        meta.note = "Matched online by title"
        return meta
    return PaperMetadata()
