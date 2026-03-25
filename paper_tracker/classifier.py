from __future__ import annotations

import hashlib
import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import httpx

from paper_tracker.models import CandidatePaper, Classification, SeedPaper

logger = logging.getLogger(__name__)

DEFAULT_PROMPT_TEMPLATE = """\
You are a research paper classifier. Your job is to determine how relevant a candidate paper is to a researcher's area of interest.

## Area of Interest
{area_description}

## Candidate Paper
Title: {title}
Authors: {authors}
Year: {year}
Venue: {venue}
Abstract: {abstract}

## Citation Context
{citation_context}

## Instructions
Classify this paper into one of three buckets:
- **core**: Directly advances or builds upon the research area. Would be a must-read.
- **adjacent**: Related work that a researcher in this area might find useful but is not central.
- **incidental**: Only tangentially related. Cites seed papers for background/context but is about a different topic.

Be skeptical. Most papers that cite a seed paper do so incidentally. A paper is only "core" if its primary contribution is within the research area. High co-citation count (citing many seed papers) is a strong signal of relevance.

Respond with ONLY a JSON object (no markdown, no explanation outside the JSON):
{{"bucket": "core|adjacent|incidental", "confidence": "high|medium|low", "rationale": "one sentence explanation"}}
"""


def _build_prompt(
    paper: CandidatePaper,
    seed_papers: list[SeedPaper],
    area_description: str,
    template: str,
) -> str:
    seed_map = {s.canonical_id: s.title for s in seed_papers}
    if paper.seed_citations:
        cited_seeds = []
        for sid in paper.seed_citations:
            title = seed_map.get(sid, sid)
            cited_seeds.append(f"  - {title}")
        citation_context = (
            f"This paper cites {paper.co_citation_count} of your seed papers:\n"
            + "\n".join(cited_seeds)
        )
    else:
        citation_context = "No citation overlap with seed papers (found via other signal source)."

    return template.format(
        area_description=area_description,
        title=paper.title,
        authors=", ".join(paper.authors) if paper.authors else "Unknown",
        year=paper.year or "Unknown",
        venue=paper.venue or "Unknown",
        abstract=paper.abstract or "Not available — classify based on title and citation context only.",
        citation_context=citation_context,
    )


def _load_prompt_template(prompt_path: Path | None) -> tuple[str, str]:
    """Load prompt template and compute its version hash."""
    if prompt_path and prompt_path.exists():
        text = prompt_path.read_text()
    else:
        text = DEFAULT_PROMPT_TEMPLATE
    version = hashlib.sha256(text.encode()).hexdigest()[:12]
    return text, version


def _parse_response(text: str) -> dict:
    """Extract JSON from LLM response, handling markdown fences."""
    text = text.strip()
    if text.startswith("```"):
        lines = text.split("\n")
        lines = [l for l in lines if not l.strip().startswith("```")]
        text = "\n".join(lines).strip()
    return json.loads(text)


class LLMClassifier:
    """Classifies papers using an OpenAI-compatible chat API."""

    def __init__(
        self,
        api_base: str = "https://api.openai.com/v1",
        api_key: str = "",
        model: str = "gpt-4o-mini",
        area_description: str = "",
        prompt_path: Path | None = None,
    ):
        self.api_base = api_base.rstrip("/")
        self.model = model
        self.area_description = area_description
        self.template, self.prompt_version = _load_prompt_template(prompt_path)
        self.client = httpx.Client(
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            timeout=60.0,
        )

    def classify(self, paper: CandidatePaper, seed_papers: list[SeedPaper]) -> Classification:
        prompt = _build_prompt(paper, seed_papers, self.area_description, self.template)
        now = datetime.now(timezone.utc)

        try:
            resp = self.client.post(
                f"{self.api_base}/chat/completions",
                json={
                    "model": self.model,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.1,
                },
            )
            resp.raise_for_status()
            data = resp.json()
            content = data["choices"][0]["message"]["content"]
            parsed = _parse_response(content)

            return Classification(
                canonical_id=paper.canonical_id,
                bucket=parsed["bucket"],
                confidence=parsed["confidence"],
                rationale=parsed["rationale"],
                prompt_version=self.prompt_version,
                model=self.model,
                classified_at=now,
            )
        except Exception as e:
            logger.error("Classification failed for %s: %s", paper.canonical_id, e)
            return Classification(
                canonical_id=paper.canonical_id,
                bucket="incidental",
                confidence="low",
                rationale=f"Classification failed: {e}",
                prompt_version=self.prompt_version,
                model=self.model,
                classified_at=now,
            )
