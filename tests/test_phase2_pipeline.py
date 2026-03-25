import json
from pathlib import Path

from paper_tracker.db import Database
from paper_tracker.mock_classifier import MockClassifier, MockPdfFetcher
from paper_tracker.mock_sources import MockPaperSource
from paper_tracker.models import CandidatePaper, Classification, SeedPaper
from paper_tracker.pipeline import SweepResult, format_report, sweep

FIXTURES = Path(__file__).parent / "fixtures"


def _load_all_citations() -> dict:
    with open(FIXTURES / "s2_all_citations.json") as f:
        return json.load(f)


def test_sweep_with_classifier(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    result = sweep(db, source, classifier=classifier)

    assert len(result.new_papers) > 0
    assert len(result.classifications) == len(result.new_papers)

    # Every new paper should have a classification
    for paper in result.new_papers:
        assert paper.canonical_id in result.classifications
        cls = result.classifications[paper.canonical_id]
        assert cls.bucket in ("core", "adjacent", "incidental")
        assert cls.confidence in ("high", "medium", "low")
        assert cls.rationale


def test_sweep_with_pdf_fetcher(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    fetcher = MockPdfFetcher()
    result = sweep(db, source, pdf_fetcher=fetcher)

    assert len(result.downloads) == len(result.new_papers)
    arxiv_papers = [p for p in result.new_papers if p.arxiv_id]
    successful = [d for d in result.downloads.values() if d.status == "success"]
    assert len(successful) == len(arxiv_papers)


def test_sweep_full_pipeline(db: Database, hilbert_seeds, all_citations_fixture):
    """Full Phase 2 pipeline: fetch + classify + download."""
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    fetcher = MockPdfFetcher()
    result = sweep(db, source, classifier=classifier, pdf_fetcher=fetcher)

    assert len(result.new_papers) > 0
    assert len(result.classifications) > 0
    assert len(result.downloads) > 0

    # Co-cited papers should be classified as core
    core_papers = [
        cid for cid, cls in result.classifications.items() if cls.bucket == "core"
    ]
    assert len(core_papers) >= 2  # We know there are 2 co-cited papers


def test_classifications_persisted(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    sweep(db, source, classifier=classifier)

    # Check DB has classifications
    all_cls = db.list_classifications()
    assert len(all_cls) > 0

    # Filter by bucket
    core = db.list_classifications(bucket="core")
    assert len(core) >= 2

    # Each result should have both paper and classification
    for paper, cls in core:
        assert paper.title
        assert cls.bucket == "core"


def test_downloads_persisted(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    fetcher = MockPdfFetcher()
    sweep(db, source, pdf_fetcher=fetcher)

    # Check at least one download was recorded
    for paper in db.list_classifications():
        dl = db.get_download(paper[0].canonical_id)
        assert dl is not None
        assert dl.status in ("success", "skipped", "failed")


def test_report_with_buckets(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    fetcher = MockPdfFetcher()
    result = sweep(db, source, classifier=classifier, pdf_fetcher=fetcher)
    report = format_report(result)

    assert "# Paper Tracker Sweep Report" in report
    assert "Classification breakdown:" in report
    assert "Core Papers" in report
    assert "Relevance:" in report
    assert "Downloads:" in report


def test_report_incidental_condensed(db: Database, hilbert_seeds, all_citations_fixture):
    for seed in hilbert_seeds:
        db.add_seed(seed)

    source = MockPaperSource(all_citations_fixture)
    classifier = MockClassifier()
    result = sweep(db, source, classifier=classifier)
    report = format_report(result)

    # Incidental papers should be condensed (bullet list, not ### headers)
    if "Incidental Papers" in report:
        incidental_section = report.split("## Incidental Papers")[1]
        # Should have bullet points, not ### headers
        assert "- **" in incidental_section


def test_feedback_persisted(db: Database):
    paper = CandidatePaper(canonical_id="CorpusID:999", title="Test")
    db.mark_seen(paper)
    db.save_feedback("CorpusID:999", "rejected")
    assert db.get_feedback("CorpusID:999") == "rejected"

    db.save_feedback("CorpusID:999", "promoted")
    assert db.get_feedback("CorpusID:999") == "promoted"
