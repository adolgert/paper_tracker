from __future__ import annotations

from datetime import datetime

from paper_tracker.models import CandidatePaper, SeedPaper
from paper_tracker.sources import _extract_candidate


class MockPaperSource:
    """Loads candidates from fixture JSON data, supporting multiple seeds."""

    def __init__(self, all_citations: dict):
        """all_citations: dict mapping seed canonical_id -> S2 citations response."""
        self.all_citations = all_citations

    def fetch(self, seeds: list[SeedPaper], since: datetime | None = None) -> list[CandidatePaper]:
        candidates: dict[str, CandidatePaper] = {}

        for seed in seeds:
            citations_data = self.all_citations.get(seed.canonical_id, {})
            for item in citations_data.get("data", []):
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
