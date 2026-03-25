from __future__ import annotations

from datetime import datetime, timezone

from paper_tracker.models import CandidatePaper, Classification, PdfResult, SeedPaper


class MockClassifier:
    """Returns deterministic classifications based on co-citation count."""

    def __init__(self, prompt_version: str = "mock-v1", model: str = "mock"):
        self.prompt_version = prompt_version
        self.model = model

    def classify(self, paper: CandidatePaper, seed_papers: list[SeedPaper]) -> Classification:
        if paper.co_citation_count >= 2:
            bucket, confidence = "core", "high"
            rationale = f"Cites {paper.co_citation_count} seed papers — strong relevance signal."
        elif paper.abstract and len(paper.abstract) > 100:
            bucket, confidence = "adjacent", "medium"
            rationale = "Has substantial abstract, likely related work."
        else:
            bucket, confidence = "incidental", "low"
            rationale = "Weak signals — likely incidental citation."

        return Classification(
            canonical_id=paper.canonical_id,
            bucket=bucket,
            confidence=confidence,
            rationale=rationale,
            prompt_version=self.prompt_version,
            model=self.model,
            classified_at=datetime.now(timezone.utc),
        )


class MockPdfFetcher:
    """Returns deterministic PDF results — 'success' for papers with arXiv IDs."""

    def __init__(self, output_dir: str = "/tmp/pdfs"):
        self.output_dir = output_dir

    def fetch(self, paper: CandidatePaper) -> PdfResult:
        if not paper.arxiv_id:
            return PdfResult(canonical_id=paper.canonical_id, status="skipped")

        filename = paper.canonical_id.replace(":", "_").replace("/", "_") + ".pdf"
        return PdfResult(
            canonical_id=paper.canonical_id,
            status="success",
            pdf_path=f"{self.output_dir}/{filename}",
            source_url=f"https://arxiv.org/pdf/{paper.arxiv_id}.pdf",
        )
