from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol


@dataclass
class SeedPaper:
    canonical_id: str
    title: str
    doi: str | None = None
    arxiv_id: str | None = None
    s2_corpus_id: str | None = None
    authors: list[str] = field(default_factory=list)
    venue: str | None = None
    year: int | None = None
    abstract: str | None = None
    added_at: datetime | None = None
    removed_at: datetime | None = None

    @property
    def authors_json(self) -> str:
        return json.dumps(self.authors)


@dataclass
class CandidatePaper:
    canonical_id: str
    title: str
    doi: str | None = None
    arxiv_id: str | None = None
    s2_corpus_id: str | None = None
    authors: list[str] = field(default_factory=list)
    venue: str | None = None
    year: int | None = None
    abstract: str | None = None
    source: str = ""
    seed_citations: list[str] = field(default_factory=list)
    co_citation_count: int = 0

    @property
    def authors_json(self) -> str:
        return json.dumps(self.authors)

    @property
    def seed_citations_json(self) -> str:
        return json.dumps(self.seed_citations)


@dataclass
class TrackedAuthor:
    s2_author_id: str
    name: str
    orcid: str | None = None
    added_at: datetime | None = None


@dataclass
class PairwiseComparison:
    id: int | None = None
    paper_a_id: str = ""
    paper_b_id: str = ""
    winner: str = ""  # a | b | skip
    compared_at: datetime | None = None


@dataclass
class Classification:
    canonical_id: str
    bucket: str  # core | adjacent | incidental
    confidence: str  # high | medium | low
    rationale: str
    prompt_version: str = ""
    model: str = ""
    classified_at: datetime | None = None


@dataclass
class PdfResult:
    canonical_id: str
    status: str  # success | failed | skipped
    pdf_path: str | None = None
    source_url: str | None = None


class PaperSource(Protocol):
    """Discovers candidate papers from an external source."""

    def fetch(self, seeds: list[SeedPaper], since: datetime | None = None) -> list[CandidatePaper]: ...


class Classifier(Protocol):
    """Classifies a paper's relevance to the research area."""

    def classify(self, paper: CandidatePaper, seed_papers: list[SeedPaper]) -> Classification: ...


class PdfFetcher(Protocol):
    """Attempts to download a PDF for a paper."""

    def fetch(self, paper: CandidatePaper) -> PdfResult: ...
