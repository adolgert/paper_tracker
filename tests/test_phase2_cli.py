import json
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from paper_tracker.cli import cli
from paper_tracker.db import Database
from paper_tracker.mock_classifier import MockClassifier, MockPdfFetcher
from paper_tracker.mock_sources import MockPaperSource
from paper_tracker.models import CandidatePaper, SeedPaper

FIXTURES = Path(__file__).parent / "fixtures"


class _NonClosingDb(Database):
    def close(self) -> None:
        pass

    def real_close(self) -> None:
        super().close()


def _mock_db():
    return _NonClosingDb(":memory:")


def _load_all_citations():
    with open(FIXTURES / "s2_all_citations.json") as f:
        return json.load(f)


def _load_seed_papers():
    with open(FIXTURES / "s2_seed_papers.json") as f:
        return json.load(f)


class FakeS2Source:
    def __init__(self):
        self.seed_papers = _load_seed_papers()
        self.all_citations = _load_all_citations()

    def resolve_to_seed(self, identifier):
        data = self.seed_papers[0]
        ext = data.get("externalIds", {})
        corpus_id = ext.get("CorpusId")
        return SeedPaper(
            canonical_id=f"CorpusID:{corpus_id}",
            title=data["title"],
            doi=ext.get("DOI"),
            arxiv_id=ext.get("ArXiv"),
            s2_corpus_id=str(corpus_id),
            authors=[a["name"] for a in data.get("authors", [])],
            venue=data.get("venue"),
            year=data.get("year"),
            abstract=data.get("abstract"),
        )

    def fetch(self, seeds, since=None):
        mock = MockPaperSource(self.all_citations)
        return mock.fetch(seeds, since)


def _setup_db_with_sweep(db, fake_source):
    """Add a seed and run a sweep with classification."""
    runner = CliRunner()
    with patch("paper_tracker.cli.get_db", return_value=db), \
         patch("paper_tracker.cli.get_source", return_value=fake_source), \
         patch("paper_tracker.cli.get_classifier", return_value=MockClassifier()), \
         patch("paper_tracker.cli.get_pdf_fetcher", return_value=MockPdfFetcher()), \
         patch("paper_tracker.cli.get_pdf_base_dir", return_value=None):
        runner.invoke(cli, ["add", "DOI:10.1109/TPAMI.2024.3363780"])
        result = runner.invoke(cli, ["sweep"])
    return result


def test_sweep_with_classification():
    db = _mock_db()
    fake_source = FakeS2Source()
    result = _setup_db_with_sweep(db, fake_source)

    assert result.exit_code == 0
    assert "Classification breakdown:" in result.output
    # With only one seed, no co-citations, so expect adjacent/incidental
    assert "Adjacent Papers" in result.output or "Incidental Papers" in result.output
    db.real_close()


def test_review_command():
    db = _mock_db()
    fake_source = FakeS2Source()
    _setup_db_with_sweep(db, fake_source)

    runner = CliRunner()
    with patch("paper_tracker.cli.get_db", return_value=db):
        result = runner.invoke(cli, ["review"])

    assert result.exit_code == 0
    assert "classified papers" in result.output
    db.real_close()


def test_review_filter_by_bucket():
    db = _mock_db()
    fake_source = FakeS2Source()
    _setup_db_with_sweep(db, fake_source)

    runner = CliRunner()
    with patch("paper_tracker.cli.get_db", return_value=db):
        result = runner.invoke(cli, ["review", "--bucket", "adjacent"])

    assert result.exit_code == 0
    assert "[adjacent/" in result.output
    # Should not contain other buckets
    assert "[core/" not in result.output
    assert "[incidental/" not in result.output
    db.real_close()


def test_reject_command():
    db = _mock_db()
    fake_source = FakeS2Source()
    _setup_db_with_sweep(db, fake_source)

    # Get a canonical_id from classifications
    all_cls = db.list_classifications()
    assert len(all_cls) > 0
    cid = all_cls[0][0].canonical_id

    runner = CliRunner()
    with patch("paper_tracker.cli.get_db", return_value=db):
        result = runner.invoke(cli, ["reject", cid])

    assert result.exit_code == 0
    assert "rejected" in result.output
    assert db.get_feedback(cid) == "rejected"
    db.real_close()


def test_reject_unknown_paper():
    db = _mock_db()
    runner = CliRunner()
    with patch("paper_tracker.cli.get_db", return_value=db):
        result = runner.invoke(cli, ["reject", "CorpusID:nonexistent"])

    assert result.exit_code == 1
    assert "not found" in result.output
    db.real_close()
