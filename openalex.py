"""OpenAlex metadata source for NameY.

OpenAlex (https://openalex.org) is a free, open scholarly index. It needs no
API key and, unlike Google Scholar, offers a real public API that is fine to
query from an application. It is used here as an alternative (or companion) to
CrossRef, and it can look a paper up either by DOI or by title.

A note on Google Scholar: it has no public API and actively blocks automated
access, so it cannot be used reliably or within its terms from a tool like
this. OpenAlex covers the same literature and is the practical choice.

Standard library only, so NameY keeps its small dependency footprint.
"""
from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request

from metadata import PaperMetadata, clean_doi

_API = "https://api.openalex.org/works"
_WORD_RE = re.compile(r"[a-z0-9]+")


def _agent(mailto: str) -> str:
    return f"NameY/1.0 (mailto:{mailto})" if mailto else "NameY/1.0 PDF-renamer"


def _get(url: str, mailto: str, timeout: int):
    if mailto:
        sep = "&" if "?" in url else "?"
        url = f"{url}{sep}mailto={urllib.parse.quote(mailto)}"
    request = urllib.request.Request(
        url, headers={"User-Agent": _agent(mailto), "Accept": "application/json"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8", "replace"))


def _work_to_meta(work: dict) -> PaperMetadata:
    authors = []
    for entry in work.get("authorships", []) or []:
        name = ((entry.get("author") or {}).get("display_name") or "").strip()
        if name:
            authors.append(name)

    journal = ""
    location = work.get("primary_location") or {}
    source = location.get("source") or {}
    if source:
        journal = (source.get("display_name") or "").strip()

    doi = clean_doi(work.get("doi") or "")
    year = work.get("publication_year")

    return PaperMetadata(
        authors=authors,
        year=str(year) if year else "",
        title=(work.get("title") or work.get("display_name") or "").strip(),
        journal=journal,
        doi=doi,
        source="openalex",
    )


def lookup_doi(doi: str, mailto: str = "", timeout: int = 20) -> PaperMetadata:
    """Resolve a DOI through OpenAlex. Raises on network/HTTP errors."""
    doi = clean_doi(doi)
    if not doi:
        raise ValueError("empty DOI")
    url = _API + "/https://doi.org/" + urllib.parse.quote(doi, safe="")
    work = _get(url, mailto, timeout)
    return _work_to_meta(work)


def _tokens(text: str) -> set:
    return set(_WORD_RE.findall((text or "").lower()))


def _title_similar(query: str, found: str) -> bool:
    """Loose check that two titles describe the same paper.

    Title search can return a near-miss, so the found title must share most
    of the query's words before NameY trusts it.
    """
    q, f = _tokens(query), _tokens(found)
    if not q or not f:
        return False
    overlap = len(q & f) / len(q)
    return overlap >= 0.6


def search_title(title: str, year: str = "", mailto: str = "",
                  timeout: int = 20) -> PaperMetadata:
    """Find a paper by title through OpenAlex.

    Returns a populated PaperMetadata when a confident match is found, or an
    empty PaperMetadata (is_empty() True) when nothing matched well enough.
    Raises on network/HTTP errors.
    """
    title = (title or "").strip()
    if len(title) < 6:
        return PaperMetadata()

    params = {"search": title, "per-page": "5"}
    url = _API + "?" + urllib.parse.urlencode(params)
    payload = _get(url, mailto, timeout)
    results = payload.get("results") or []

    for work in results:
        found_title = work.get("title") or work.get("display_name") or ""
        if not _title_similar(title, found_title):
            continue
        meta = _work_to_meta(work)
        if year and meta.year and abs(int(meta.year or 0) - int(year or 0)) > 1:
            continue  # same title, wrong year - keep looking
        meta.note = "Matched online by title"
        return meta
    return PaperMetadata()
