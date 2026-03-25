"""End-to-end integration tests using mocks for all external boundaries.

Each test runs the full pipeline against an in-memory SQLite DB with
real fixture data, mock classifier, and mock PDF fetcher.
"""

import json
from pathlib import Path

from paper_tracker.db import Database
from paper_tracker.mock_classifier import MockClassifier, MockPdfFetcher
from paper_tracker.mock_sources import MockPaperSource
from paper_tracker.models import CandidatePaper, Classification
from paper_tracker.pipeline import format_report, sweep

FIXTURES = Path(__file__).parent / "fixtures"


def _load_all_citations() -> dict:
    with open(FIXTURES / "s2_all_citations.json") as f:
        return json.load(f)


def test_full_sweep_db_state(db, hilbert_seeds, all_citations_fixture):
    """After a full sweep, DB should contain seen papers, classifications, and downloads."""
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    fetcher = MockPdfFetcher()
    result = sweep(db, source, classifier=classifier, pdf_fetcher=fetcher)

    # Every new paper should be in seen_papers
    for paper in result.new_papers:
        assert db.is_seen(paper.canonical_id)

    # Every new paper should have a classification in the DB
    for paper in result.new_papers:
        cls = db.get_classification(paper.canonical_id)
        assert cls is not None
        assert cls.bucket in ("core", "adjacent", "incidental")
        assert cls.prompt_version == "mock-v1"

    # Every new paper should have a download record
    for paper in result.new_papers:
        dl = db.get_download(paper.canonical_id)
        assert dl is not None
        if paper.arxiv_id:
            assert dl.status == "success"
            assert dl.pdf_path is not None
        else:
            assert dl.status == "skipped"


def test_full_sweep_idempotent_with_classification(db, hilbert_seeds, all_citations_fixture):
    """Second sweep should find zero new papers even with classifier/fetcher active."""
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    fetcher = MockPdfFetcher()

    result1 = sweep(db, source, classifier=classifier, pdf_fetcher=fetcher)
    assert len(result1.new_papers) > 0
    assert len(result1.classifications) > 0

    result2 = sweep(db, source, classifier=classifier, pdf_fetcher=fetcher)
    assert len(result2.new_papers) == 0
    assert len(result2.classifications) == 0
    assert len(result2.downloads) == 0
    assert result2.already_seen == result2.total_candidates


def test_full_sweep_report_structure(db, hilbert_seeds, all_citations_fixture):
    """Report should contain all expected sections for a classified sweep."""
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    fetcher = MockPdfFetcher()
    result = sweep(db, source, classifier=classifier, pdf_fetcher=fetcher)
    report = format_report(result)

    # Header
    assert "# Paper Tracker Sweep Report" in report

    # Stats
    assert "Total candidates found:" in report
    assert "Already seen:" in report
    assert "New papers:" in report
    assert "Classification breakdown:" in report
    assert "Downloads:" in report

    # Bucket sections — co-cited papers exist so core should appear
    assert "## Core Papers" in report

    # Core papers should have full detail (with markdown bold)
    assert "**Relevance:** core" in report
    assert "**Rationale:**" in report

    # Incidental papers should be condensed (bullet list)
    if "## Incidental Papers" in report:
        section = report.split("## Incidental Papers")[1]
        # Condensed format: bullet points
        assert "- **" in section


def test_full_sweep_co_citations_classified_core(db, hilbert_seeds, all_citations_fixture):
    """Papers citing multiple seeds should be classified as core by the mock classifier."""
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    result = sweep(db, source, classifier=classifier)

    core = [
        (p, result.classifications[p.canonical_id])
        for p in result.new_papers
        if result.classifications[p.canonical_id].bucket == "core"
    ]
    assert len(core) >= 2

    for paper, cls in core:
        assert paper.co_citation_count >= 2
        assert cls.confidence == "high"


def test_feedback_detection_after_sweep(db, hilbert_seeds, all_citations_fixture, tmp_path):
    """Moving a PDF between bucket dirs should be detected as feedback."""
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()

    # First sweep without PDF organization (no pdf_base_dir)
    result1 = sweep(db, source, classifier=classifier)

    # Simulate a PDF in the "wrong" bucket: classified as adjacent, but user moved to core
    adjacent_papers = [
        p for p in result1.new_papers
        if result1.classifications[p.canonical_id].bucket == "adjacent"
    ]
    assert len(adjacent_papers) > 0
    paper = adjacent_papers[0]

    # Create a PDF in the core directory (user moved it)
    filename = paper.canonical_id.replace(":", "_").replace("/", "_") + ".pdf"
    core_dir = tmp_path / "core" / "2025" / "03"
    core_dir.mkdir(parents=True)
    (core_dir / filename).write_bytes(b"%PDF-fake")

    # Run sweep again — should detect the feedback
    result2 = sweep(
        db, source, classifier=classifier,
        pdf_base_dir=tmp_path,
    )
    assert len(result2.feedback_corrections) > 0

    correction = next(
        (c for c in result2.feedback_corrections if c[0] == paper.canonical_id), None
    )
    assert correction is not None
    old_bucket, new_bucket = correction[1], correction[2]
    assert old_bucket == "adjacent"
    assert new_bucket == "core"

    # Feedback should be persisted in DB
    fb = db.get_feedback(paper.canonical_id)
    assert fb is not None
    assert "reclassified" in fb


def test_promote_adds_seed_and_records_feedback(db, hilbert_seeds, all_citations_fixture):
    """Promoting a seen paper should add it as a seed and record feedback."""
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    result = sweep(db, source)

    paper = result.new_papers[0]
    assert not db.is_seed(paper.canonical_id)

    # Manually do what the promote CLI command does (without S2 API call)
    from paper_tracker.models import SeedPaper
    new_seed = SeedPaper(
        canonical_id=paper.canonical_id,
        title=paper.title,
        doi=paper.doi,
        arxiv_id=paper.arxiv_id,
        s2_corpus_id=paper.s2_corpus_id,
        authors=paper.authors,
        venue=paper.venue,
        year=paper.year,
        abstract=paper.abstract,
    )
    db.add_seed(new_seed)
    db.save_feedback(paper.canonical_id, "promoted")

    assert db.is_seed(paper.canonical_id)
    assert db.get_feedback(paper.canonical_id) == "promoted"

    # Next sweep should not return the promoted paper as a candidate
    result2 = sweep(db, source)
    promoted_ids = {p.canonical_id for p in result2.new_papers}
    assert paper.canonical_id not in promoted_ids


def test_review_after_sweep(db, hilbert_seeds, all_citations_fixture):
    """list_classifications should return results filterable by bucket and date."""
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    sweep(db, source, classifier=classifier)

    # All classifications
    all_cls = db.list_classifications()
    assert len(all_cls) > 0

    # Filter by bucket
    core = db.list_classifications(bucket="core")
    adjacent = db.list_classifications(bucket="adjacent")
    incidental = db.list_classifications(bucket="incidental")
    assert len(core) + len(adjacent) + len(incidental) == len(all_cls)

    # Each entry has both paper and classification with matching IDs
    for paper, cls in all_cls:
        assert paper.canonical_id == cls.canonical_id
        assert paper.title
        assert cls.bucket in ("core", "adjacent", "incidental")
        assert cls.rationale


def test_reject_then_review_shows_feedback(db, hilbert_seeds, all_citations_fixture):
    """Rejected papers should show feedback status in review."""
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    sweep(db, source, classifier=classifier)

    all_cls = db.list_classifications()
    paper, cls = all_cls[0]

    db.save_feedback(paper.canonical_id, "rejected")
    assert db.get_feedback(paper.canonical_id) == "rejected"

    # Overwrite with promoted
    db.save_feedback(paper.canonical_id, "promoted")
    assert db.get_feedback(paper.canonical_id) == "promoted"
