import json
from pathlib import Path

from paper_tracker.db import Database
from paper_tracker.mock_sources import MockPaperSource
from paper_tracker.models import SeedPaper
from paper_tracker.pipeline import SweepResult, format_report, sweep

FIXTURES = Path(__file__).parent / "fixtures"


def _load_all_citations() -> dict:
    with open(FIXTURES / "s2_all_citations.json") as f:
        return json.load(f)


def test_sweep_finds_new_papers(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)
    source = MockPaperSource(all_citations_fixture)
    result = sweep(db, source)

    assert result.total_candidates > 0
    assert len(result.new_papers) > 0
    assert result.already_seen + len(result.new_papers) == result.total_candidates


def test_sweep_idempotent(db: Database, hilbert_seeds, all_citations_fixture):
    """Running sweep twice produces no new papers on second run."""
    for seed in hilbert_seeds:
        db.add_seed(seed)
    source = MockPaperSource(all_citations_fixture)

    result1 = sweep(db, source)
    assert len(result1.new_papers) > 0

    result2 = sweep(db, source)
    assert len(result2.new_papers) == 0
    assert result2.already_seen == result2.total_candidates


def test_sweep_no_seeds(db: Database, all_citations_fixture):
    source = MockPaperSource(all_citations_fixture)
    result = sweep(db, source)
    assert result.total_candidates == 0
    assert len(result.new_papers) == 0


def test_sweep_excludes_seed_papers(db: Database, hilbert_seeds, all_citations_fixture):
    """Seed papers themselves should not appear as candidates."""
    for seed in hilbert_seeds:
        db.add_seed(seed)
    source = MockPaperSource(all_citations_fixture)
    result = sweep(db, source)
    seed_ids = {s.canonical_id for s in hilbert_seeds}
    candidate_ids = {p.canonical_id for p in result.new_papers}
    assert seed_ids.isdisjoint(candidate_ids)


def test_co_citation_merging(db: Database, hilbert_seeds, all_citations_fixture):
    """Papers citing multiple seeds should have co_citation_count > 1."""
    for seed in hilbert_seeds:
        db.add_seed(seed)
    source = MockPaperSource(all_citations_fixture)
    result = sweep(db, source)

    multi_cited = [p for p in result.new_papers if p.co_citation_count > 1]
    assert len(multi_cited) >= 2, (
        f"Expected at least 2 papers citing multiple seeds, got {len(multi_cited)}"
    )
    for p in multi_cited:
        assert len(p.seed_citations) == p.co_citation_count
        assert len(p.seed_citations) >= 2


def test_co_citations_sorted_first(db: Database, hilbert_seeds, all_citations_fixture):
    """Papers with higher co-citation count should appear first."""
    for seed in hilbert_seeds:
        db.add_seed(seed)
    source = MockPaperSource(all_citations_fixture)
    result = sweep(db, source)

    counts = [p.co_citation_count for p in result.new_papers]
    assert counts == sorted(counts, reverse=True)


def test_format_report_with_papers(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)
    source = MockPaperSource(all_citations_fixture)
    result = sweep(db, source)
    report = format_report(result)

    assert "# Paper Tracker Sweep Report" in report
    assert "New papers:" in report
    assert "## New Papers" in report
    assert "Co-citations:" in report  # at least one multi-cited paper


def test_format_report_no_papers():
    result = SweepResult()
    report = format_report(result)
    assert "No new papers found." in report
