"""Pairwise comparison session for relevance feedback.

Presents two papers side by side and asks the researcher to choose which is more
relevant. Strategically selects pairs: low-confidence classifications first, then
papers near bucket boundaries.

Works over SSH with no external TUI dependency — uses simple terminal output.
"""

from __future__ import annotations

import random
from datetime import datetime, timezone

import click

from paper_tracker.db import Database
from paper_tracker.models import CandidatePaper, Classification, PairwiseComparison


def select_pairs(
    db: Database, count: int,
) -> list[tuple[CandidatePaper, Classification, CandidatePaper, Classification]]:
    """Select strategic pairs for comparison.

    Priority:
    1. Low-confidence papers (most uncertain)
    2. Papers near bucket boundaries (adjacent papers)
    3. Random from remaining
    """
    all_cls = db.list_classifications()
    if len(all_cls) < 2:
        return []

    # Sort by priority: low confidence first, then medium, then high
    confidence_order = {"low": 0, "medium": 1, "high": 2}
    sorted_papers = sorted(
        all_cls,
        key=lambda x: confidence_order.get(x[1].confidence, 2),
    )

    # Build candidate pool, preferring uncertain papers
    pool = sorted_papers[:]
    pairs = []
    used = set()

    for _ in range(count):
        if len(pool) < 2:
            break

        # Pick first unused paper (highest priority)
        a_idx = None
        for i, (p, c) in enumerate(pool):
            if p.canonical_id not in used:
                a_idx = i
                break
        if a_idx is None:
            break

        paper_a, cls_a = pool[a_idx]
        used.add(paper_a.canonical_id)

        # Pick second paper: prefer different bucket or different confidence
        b_idx = None
        for i, (p, c) in enumerate(pool):
            if p.canonical_id not in used and c.bucket != cls_a.bucket:
                b_idx = i
                break
        if b_idx is None:
            for i, (p, c) in enumerate(pool):
                if p.canonical_id not in used:
                    b_idx = i
                    break
        if b_idx is None:
            break

        paper_b, cls_b = pool[b_idx]
        used.add(paper_b.canonical_id)

        pairs.append((paper_a, cls_a, paper_b, cls_b))

    return pairs


def _display_paper(paper: CandidatePaper, cls: Classification, label: str) -> None:
    """Display a paper summary."""
    authors = ", ".join(paper.authors[:3])
    if len(paper.authors) > 3:
        authors += " et al."

    click.echo(f"\n  [{label}] {paper.title}")
    click.echo(f"  Authors: {authors}")
    click.echo(f"  Year: {paper.year or '?'}  Venue: {paper.venue or '?'}")
    click.echo(f"  Classification: {cls.bucket} ({cls.confidence})")
    click.echo(f"  Rationale: {cls.rationale}")
    if paper.abstract:
        abstract = paper.abstract[:200] + "..." if len(paper.abstract) > 200 else paper.abstract
        click.echo(f"  Abstract: {abstract}")
    if paper.co_citation_count > 1:
        click.echo(f"  Co-citations: {paper.co_citation_count} seed papers")


def run_comparison_session(db: Database, count: int) -> int:
    """Run an interactive pairwise comparison session. Returns number of comparisons made."""
    pairs = select_pairs(db, count)
    if not pairs:
        click.echo("Not enough classified papers for comparison (need at least 2).")
        return 0

    click.echo(f"\nPairwise comparison session: {len(pairs)} pairs")
    click.echo("For each pair, choose which paper is MORE relevant to your research area.")
    click.echo("Enter: a, b, s(kip), or q(uit)\n")

    completed = 0
    for i, (paper_a, cls_a, paper_b, cls_b) in enumerate(pairs, 1):
        click.echo(f"{'='*60}")
        click.echo(f"Pair {i}/{len(pairs)}")

        _display_paper(paper_a, cls_a, "A")
        _display_paper(paper_b, cls_b, "B")

        click.echo()
        while True:
            choice = click.prompt("  Which is more relevant? (a/b/s/q)", type=str).strip().lower()
            if choice in ("a", "b", "s", "skip", "q", "quit"):
                break
            click.echo("  Invalid choice. Enter a, b, s(kip), or q(uit).")

        if choice in ("q", "quit"):
            click.echo("Session ended.")
            break

        winner = "skip" if choice in ("s", "skip") else choice
        comp = PairwiseComparison(
            paper_a_id=paper_a.canonical_id,
            paper_b_id=paper_b.canonical_id,
            winner=winner,
            compared_at=datetime.now(timezone.utc),
        )
        db.save_comparison(comp)
        completed += 1

    click.echo(f"\nCompleted {completed} comparisons. Total in database: {db.count_comparisons()}")
    return completed
