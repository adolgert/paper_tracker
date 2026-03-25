from __future__ import annotations

import logging
import time
from datetime import datetime

import httpx

from paper_tracker.models import CandidatePaper, SeedPaper, TrackedAuthor

logger = logging.getLogger(__name__)

S2_API_BASE = "https://api.semanticscholar.org/graph/v1"
S2_PAPER_FIELDS = "externalIds,title,authors,venue,year,abstract"
_CITATION_SUBFIELDS = ",".join(f"citingPaper.{f}" for f in S2_PAPER_FIELDS.split(","))
S2_CITATION_FIELDS = _CITATION_SUBFIELDS
S2_AUTHOR_FIELDS = "name,externalIds,affiliations"
S2_AUTHOR_PAPER_FIELDS = S2_PAPER_FIELDS


def resolve_paper_id(identifier: str) -> str:
    """Normalize an identifier for the S2 API.

    Accepts DOI, arXiv ID, or S2 corpus ID in various formats:
      - DOI:10.xxxx/... or 10.xxxx/...
      - arXiv:2301.00001 or 2301.00001
      - S2:12345 or CorpusID:12345
    """
    identifier = identifier.strip()
    if identifier.lower().startswith("doi:"):
        return identifier
    if identifier.lower().startswith("arxiv:"):
        return identifier
    if identifier.lower().startswith("corpusid:") or identifier.lower().startswith("s2:"):
        cid = identifier.split(":", 1)[1]
        return f"CorpusID:{cid}"
    if identifier.startswith("10."):
        return f"DOI:{identifier}"
    if "/" not in identifier and "." in identifier:
        return f"ARXIV:{identifier}"
    return identifier


def _extract_candidate(citing: dict, seed_id: str) -> CandidatePaper | None:
    """Convert a S2 citing-paper response into a CandidatePaper."""
    paper = citing.get("citingPaper", citing)
    if not paper or not paper.get("title"):
        return None

    ext = paper.get("externalIds") or {}
    corpus_id = ext.get("CorpusId") or ext.get("CorpusID")
    canonical = (
        f"CorpusID:{corpus_id}" if corpus_id
        else f"DOI:{ext['DOI']}" if ext.get("DOI")
        else f"ARXIV:{ext['ArXiv']}" if ext.get("ArXiv")
        else None
    )
    if canonical is None:
        return None

    authors = [a.get("name", "") for a in (paper.get("authors") or [])]

    return CandidatePaper(
        canonical_id=canonical,
        title=paper["title"],
        doi=ext.get("DOI"),
        arxiv_id=ext.get("ArXiv"),
        s2_corpus_id=str(corpus_id) if corpus_id else None,
        authors=authors,
        venue=paper.get("venue") or None,
        year=paper.get("year"),
        abstract=paper.get("abstract"),
        source="semantic_scholar_citations",
        seed_citations=[seed_id],
        co_citation_count=1,
    )


def _extract_author_paper(paper: dict, author_id: str) -> CandidatePaper | None:
    """Convert an S2 author-paper response into a CandidatePaper."""
    if not paper or not paper.get("title"):
        return None

    ext = paper.get("externalIds") or {}
    corpus_id = ext.get("CorpusId") or ext.get("CorpusID")
    canonical = (
        f"CorpusID:{corpus_id}" if corpus_id
        else f"DOI:{ext['DOI']}" if ext.get("DOI")
        else f"ARXIV:{ext['ArXiv']}" if ext.get("ArXiv")
        else None
    )
    if canonical is None:
        return None

    authors = [a.get("name", "") for a in (paper.get("authors") or [])]

    return CandidatePaper(
        canonical_id=canonical,
        title=paper["title"],
        doi=ext.get("DOI"),
        arxiv_id=ext.get("ArXiv"),
        s2_corpus_id=str(corpus_id) if corpus_id else None,
        authors=authors,
        venue=paper.get("venue") or None,
        year=paper.get("year"),
        abstract=paper.get("abstract"),
        source=f"tracked_author:{author_id}",
        seed_citations=[],
        co_citation_count=0,
    )


class S2Client:
    """Shared Semantic Scholar API client with rate limiting and retries."""

    def __init__(self, api_key: str | None = None, requests_per_second: float = 1.0):
        self.api_key = api_key
        self.min_interval = 1.0 / requests_per_second
        self._last_request: float = 0
        headers = {}
        if api_key:
            headers["x-api-key"] = api_key
        self.client = httpx.Client(
            base_url=S2_API_BASE,
            headers=headers,
            timeout=30.0,
        )

    def get(self, url: str, params: dict | None = None) -> httpx.Response:
        self._rate_limit()
        for attempt in range(3):
            resp = self.client.get(url, params=params)
            if resp.status_code == 429:
                wait = 2 ** (attempt + 1)
                logger.warning("Rate limited by S2 API, waiting %ds", wait)
                time.sleep(wait)
                continue
            resp.raise_for_status()
            return resp
        resp.raise_for_status()
        return resp

    def _rate_limit(self) -> None:
        elapsed = time.monotonic() - self._last_request
        if elapsed < self.min_interval:
            time.sleep(self.min_interval - elapsed)
        self._last_request = time.monotonic()


class SemanticScholarSource:
    """Fetches forward citations from Semantic Scholar API."""

    def __init__(self, api_key: str | None = None, requests_per_second: float = 1.0):
        self._client = S2Client(api_key=api_key, requests_per_second=requests_per_second)

    def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        return self._client.get(url, params=params)

    def fetch_paper(self, identifier: str) -> dict:
        """Fetch metadata for a single paper."""
        paper_id = resolve_paper_id(identifier)
        resp = self._get(f"/paper/{paper_id}", params={"fields": S2_PAPER_FIELDS})
        return resp.json()

    def fetch_citations(self, identifier: str, limit: int = 1000) -> list[dict]:
        """Fetch all papers citing a given paper, with pagination."""
        paper_id = resolve_paper_id(identifier)
        all_citations: list[dict] = []
        offset = 0
        page_size = min(limit, 1000)

        while offset < limit:
            resp = self._get(
                f"/paper/{paper_id}/citations",
                params={"fields": S2_CITATION_FIELDS, "offset": offset, "limit": page_size},
            )
            data = resp.json()
            batch = data.get("data", [])
            if not batch:
                break
            all_citations.extend(batch)
            offset += len(batch)
            if offset >= data.get("next", offset):
                break

        return all_citations

    def fetch(self, seeds: list[SeedPaper], since: datetime | None = None) -> list[CandidatePaper]:
        """Fetch forward citations for all seed papers, merging co-citations."""
        candidates: dict[str, CandidatePaper] = {}

        for seed in seeds:
            sid = seed.s2_corpus_id or seed.doi or seed.arxiv_id
            if not sid:
                logger.warning("Seed %s has no usable ID for S2 lookup, skipping", seed.canonical_id)
                continue

            try:
                raw_citations = self.fetch_citations(seed.canonical_id)
            except httpx.HTTPStatusError as e:
                logger.error("Failed to fetch citations for %s: %s", seed.canonical_id, e)
                continue

            for item in raw_citations:
                cand = _extract_candidate(item, seed.canonical_id)
                if cand is None:
                    continue

                if since and cand.year and cand.year < since.year:
                    continue

                if cand.canonical_id in candidates:
                    existing = candidates[cand.canonical_id]
                    if seed.canonical_id not in existing.seed_citations:
                        existing.seed_citations.append(seed.canonical_id)
                        existing.co_citation_count = len(existing.seed_citations)
                else:
                    candidates[cand.canonical_id] = cand

        result = list(candidates.values())
        result.sort(key=lambda c: c.co_citation_count, reverse=True)
        return result

    def resolve_to_seed(self, identifier: str) -> SeedPaper:
        """Resolve an identifier to a SeedPaper with full metadata."""
        data = self.fetch_paper(identifier)
        ext = data.get("externalIds") or {}
        corpus_id = ext.get("CorpusId") or ext.get("CorpusID")
        canonical = (
            f"CorpusID:{corpus_id}" if corpus_id
            else f"DOI:{ext['DOI']}" if ext.get("DOI")
            else f"ARXIV:{ext['ArXiv']}" if ext.get("ArXiv")
            else resolve_paper_id(identifier)
        )
        authors = [a.get("name", "") for a in (data.get("authors") or [])]
        return SeedPaper(
            canonical_id=canonical,
            title=data.get("title", ""),
            doi=ext.get("DOI"),
            arxiv_id=ext.get("ArXiv"),
            s2_corpus_id=str(corpus_id) if corpus_id else None,
            authors=authors,
            venue=data.get("venue") or None,
            year=data.get("year"),
            abstract=data.get("abstract"),
        )


class SemanticScholarAuthorSource:
    """Fetches recent papers by tracked authors from Semantic Scholar API."""

    def __init__(self, api_key: str | None = None, requests_per_second: float = 1.0):
        self._client = S2Client(api_key=api_key, requests_per_second=requests_per_second)

    def resolve_author(self, identifier: str) -> TrackedAuthor:
        """Resolve an author by S2 author ID or ORCID."""
        if identifier.startswith("ORCID:") or identifier.startswith("orcid:"):
            orcid = identifier.split(":", 1)[1]
            resp = self._client.get(
                f"/author/ORCID:{orcid}",
                params={"fields": S2_AUTHOR_FIELDS},
            )
        else:
            resp = self._client.get(
                f"/author/{identifier}",
                params={"fields": S2_AUTHOR_FIELDS},
            )
        data = resp.json()
        ext = data.get("externalIds") or {}
        return TrackedAuthor(
            s2_author_id=str(data["authorId"]),
            name=data.get("name", ""),
            orcid=ext.get("ORCID"),
        )

    def fetch_author_papers(
        self, author_id: str, limit: int = 100, since_year: int | None = None,
    ) -> list[dict]:
        """Fetch papers by an author, with pagination."""
        all_papers: list[dict] = []
        offset = 0
        page_size = min(limit, 100)

        while offset < limit:
            params: dict = {
                "fields": S2_AUTHOR_PAPER_FIELDS,
                "offset": offset,
                "limit": page_size,
            }
            resp = self._client.get(f"/author/{author_id}/papers", params=params)
            data = resp.json()
            batch = data.get("data", [])
            if not batch:
                break
            all_papers.extend(batch)
            offset += len(batch)
            if offset >= data.get("next", offset):
                break

        if since_year:
            all_papers = [p for p in all_papers if (p.get("year") or 0) >= since_year]

        return all_papers

    def fetch_for_authors(
        self, authors: list[TrackedAuthor], since: datetime | None = None,
    ) -> list[CandidatePaper]:
        """Fetch recent papers for all tracked authors."""
        since_year = since.year if since else None
        candidates: dict[str, CandidatePaper] = {}

        for author in authors:
            try:
                papers = self.fetch_author_papers(
                    author.s2_author_id, since_year=since_year,
                )
            except httpx.HTTPStatusError as e:
                logger.error("Failed to fetch papers for author %s: %s", author.s2_author_id, e)
                continue

            for paper_data in papers:
                cand = _extract_author_paper(paper_data, author.s2_author_id)
                if cand is None:
                    continue
                if cand.canonical_id not in candidates:
                    candidates[cand.canonical_id] = cand

        return list(candidates.values())
