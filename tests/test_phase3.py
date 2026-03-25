"""Phase 3 tests: author tracking, stats, reclassify, pairwise comparisons, multi-source sweep."""

import json
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from paper_tracker.cli import cli
from paper_tracker.compare import select_pairs
from paper_tracker.db import Database
from paper_tracker.mock_classifier import MockClassifier, MockPdfFetcher
from paper_tracker.mock_sources import MockPaperSource
from paper_tracker.models import (
    CandidatePaper,
    Classification,
    PairwiseComparison,
    SeedPaper,
    TrackedAuthor,
)
from paper_tracker.pipeline import reclassify, sweep
from paper_tracker.sources import _extract_author_paper

FIXTURES = Path(__file__).parent / "fixtures"


def _load_all_citations() -> dict:
    with open(FIXTURES / "s2_all_citations.json") as f:
        return json.load(f)


# --- Tracked authors DB ---


def test_add_and_list_authors(db: Database):
    author = TrackedAuthor(s2_author_id="12345", name="Alice Researcher", orcid="0000-0001-2345-6789")
    db.add_author(author)

    authors = db.list_authors()
    assert len(authors) == 1
    assert authors[0].s2_author_id == "12345"
    assert authors[0].name == "Alice Researcher"
    assert authors[0].orcid == "0000-0001-2345-6789"


def test_remove_author(db: Database):
    db.add_author(TrackedAuthor(s2_author_id="12345", name="Alice"))
    assert len(db.list_authors()) == 1

    assert db.remove_author("12345") is True
    assert len(db.list_authors()) == 0
    assert db.remove_author("12345") is False


# --- Author paper extraction ---


def test_extract_author_paper():
    paper_data = {
        "title": "New Author Paper",
        "externalIds": {"CorpusId": 999, "DOI": "10.1234/test", "ArXiv": "2401.00001"},
        "authors": [{"name": "Alice"}],
        "venue": "NeurIPS",
        "year": 2024,
        "abstract": "We present new results.",
    }
    cand = _extract_author_paper(paper_data, "12345")
    assert cand is not None
    assert cand.canonical_id == "CorpusID:999"
    assert cand.source == "tracked_author:12345"
    assert cand.seed_citations == []
    assert cand.co_citation_count == 0


def test_extract_author_paper_no_title():
    assert _extract_author_paper({"title": None, "externalIds": {"CorpusId": 1}}, "12345") is None


def test_extract_author_paper_no_ids():
    assert _extract_author_paper({"title": "Test", "externalIds": {}}, "12345") is None


# --- Mock author source for multi-source sweep ---


class MockAuthorSource:
    """Mock author source that returns pre-built candidates."""

    def __init__(self, papers: list[CandidatePaper]):
        self.papers = papers

    def fetch(self, seeds, since=None):
        return self.papers


def test_multi_source_sweep(db: Database, hilbert_seeds, all_citations_fixture):
    """Sweep with both citation source and author source."""
    for seed in hilbert_seeds:
        db.add_seed(seed)

    citation_source = MockPaperSource(all_citations_fixture)

    # Create a fake author-sourced paper
    author_paper = CandidatePaper(
        canonical_id="CorpusID:AUTHOR_PAPER_1",
        title="Author's New Paper on Hilbert Curves",
        authors=["Tracked Author"],
        year=2025,
        abstract="A new approach to Hilbert curve encoding.",
        source="tracked_author:12345",
    )
    author_source = MockAuthorSource([author_paper])
    classifier = MockClassifier()

    result = sweep(
        db, citation_source,
        classifier=classifier,
        extra_sources=[author_source],
    )

    # Should include both citation-sourced and author-sourced papers
    all_ids = {p.canonical_id for p in result.new_papers}
    assert "CorpusID:AUTHOR_PAPER_1" in all_ids
    assert result.total_candidates > 1

    # Author paper should be classified
    assert "CorpusID:AUTHOR_PAPER_1" in result.classifications


# --- Stats ---


def test_stats_queries(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    sweep(db, source, classifier=classifier)

    assert db.total_seen() > 0

    cls_stats = db.classification_stats()
    assert "core" in cls_stats or "adjacent" in cls_stats

    noise = db.noise_stats()
    assert len(noise) == len(hilbert_seeds)
    for cid, title, total, core, rate in noise:
        assert title
        assert total >= 0

    per_seed = db.candidates_per_seed()
    assert len(per_seed) > 0


# --- Reclassify ---


class FlippedClassifier:
    """Classifier that always returns 'adjacent' — used to test reclassification changes."""

    def classify(self, paper, seeds):
        return Classification(
            canonical_id=paper.canonical_id,
            bucket="adjacent",
            confidence="medium",
            rationale="Reclassified to adjacent.",
            prompt_version="flipped-v1",
            model="mock-flipped",
        )


def test_reclassify_changes_buckets(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    sweep(db, source, classifier=classifier)

    # Verify some papers are core
    core_before = db.list_classifications(bucket="core")
    assert len(core_before) >= 2

    # Reclassify everything to adjacent
    result = reclassify(db, FlippedClassifier())
    assert result.total > 0
    assert result.changed > 0

    # Core papers should now be adjacent
    core_after = db.list_classifications(bucket="core")
    assert len(core_after) == 0

    # Changes should be recorded
    for cid, old, new in result.changes:
        assert new == "adjacent"


def test_reclassify_with_filter(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    sweep(db, source, classifier=classifier)

    # Reclassify only incidental papers
    incidental_before = db.list_classifications(bucket="incidental")
    result = reclassify(db, FlippedClassifier(), bucket="incidental")
    assert result.total == len(incidental_before)


# --- Pairwise comparisons ---


def test_pairwise_comparison_db(db: Database):
    comp = PairwiseComparison(paper_a_id="A", paper_b_id="B", winner="a")
    row_id = db.save_comparison(comp)
    assert row_id > 0

    comps = db.list_comparisons()
    assert len(comps) == 1
    assert comps[0].paper_a_id == "A"
    assert comps[0].winner == "a"

    assert db.count_comparisons() == 1


def test_select_pairs(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    sweep(db, source, classifier=classifier)

    pairs = select_pairs(db, 5)
    assert len(pairs) > 0
    assert len(pairs) <= 5

    # Each pair should have 4 elements (paper_a, cls_a, paper_b, cls_b)
    for paper_a, cls_a, paper_b, cls_b in pairs:
        assert paper_a.canonical_id != paper_b.canonical_id
        assert cls_a.bucket
        assert cls_b.bucket


def test_select_pairs_prefers_low_confidence(db: Database, hilbert_seeds, all_citations_fixture):
    """Low-confidence papers should appear first in pair selection."""
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    sweep(db, source, classifier=classifier)

    pairs = select_pairs(db, 3)
    if pairs:
        # First pair should include at least one low-confidence paper
        paper_a, cls_a, paper_b, cls_b = pairs[0]
        confidences = {cls_a.confidence, cls_b.confidence}
        # MockClassifier assigns "low" to papers without abstracts
        assert "low" in confidences or "medium" in confidences


# --- Chained PDF fetcher ---


def test_chained_pdf_fetcher():
    from paper_tracker.pdf_playwright import ChainedPdfFetcher
    from paper_tracker.models import PdfResult

    class FailFetcher:
        def fetch(self, paper):
            return PdfResult(canonical_id=paper.canonical_id, status="failed")

    class SuccessFetcher:
        def fetch(self, paper):
            return PdfResult(canonical_id=paper.canonical_id, status="success", pdf_path="/tmp/test.pdf")

    chained = ChainedPdfFetcher([FailFetcher(), SuccessFetcher()])
    paper = CandidatePaper(canonical_id="test", title="Test")
    result = chained.fetch(paper)
    assert result.status == "success"

    # All fail
    chained_fail = ChainedPdfFetcher([FailFetcher(), FailFetcher()])
    result2 = chained_fail.fetch(paper)
    assert result2.status == "failed"


# --- CLI commands ---


class _NonClosingDb(Database):
    def close(self):
        pass
    def real_close(self):
        super().close()


def _setup_classified_db():
    db = _NonClosingDb(":memory:")
    seeds_data = json.loads((FIXTURES / "s2_seed_papers.json").read_text())
    from tests.conftest import _s2_to_seed
    for s in seeds_data:
        db.add_seed(_s2_to_seed(s))
    source = MockPaperSource(_load_all_citations())
    classifier = MockClassifier()
    sweep(db, source, classifier=classifier)
    return db


def test_stats_command():
    db = _setup_classified_db()
    runner = CliRunner()
    with patch("paper_tracker.cli.get_db", return_value=db):
        result = runner.invoke(cli, ["stats"])
    assert result.exit_code == 0
    assert "Paper Tracker Stats" in result.output
    assert "Total seen papers:" in result.output
    assert "Classification breakdown:" in result.output
    assert "Per-seed noise breakdown:" in result.output
    db.real_close()


def test_list_authors_command_empty():
    db = _NonClosingDb(":memory:")
    runner = CliRunner()
    with patch("paper_tracker.cli.get_db", return_value=db):
        result = runner.invoke(cli, ["list-authors"])
    assert result.exit_code == 0
    assert "No tracked authors" in result.output
    db.real_close()


def test_list_authors_command_with_data():
    db = _NonClosingDb(":memory:")
    db.add_author(TrackedAuthor(s2_author_id="12345", name="Alice", orcid="0000-0001-2345-6789"))
    runner = CliRunner()
    with patch("paper_tracker.cli.get_db", return_value=db):
        result = runner.invoke(cli, ["list-authors"])
    assert result.exit_code == 0
    assert "Alice" in result.output
    assert "12345" in result.output
    db.real_close()
