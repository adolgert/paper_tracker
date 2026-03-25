import json
from pathlib import Path
from unittest.mock import patch

from click.testing import CliRunner

from paper_tracker.cli import cli
from paper_tracker.db import Database
from paper_tracker.mock_sources import MockPaperSource

FIXTURES = Path(__file__).parent / "fixtures"


class _NonClosingDb(Database):
    """Database that ignores close() so it survives across CLI invocations in tests."""
    def close(self) -> None:
        pass

    def real_close(self) -> None:
        super().close()


def _mock_db():
    return _NonClosingDb(":memory:")


def _load_seed_papers():
    with open(FIXTURES / "s2_seed_papers.json") as f:
        return json.load(f)


def _load_all_citations():
    with open(FIXTURES / "s2_all_citations.json") as f:
        return json.load(f)


class FakeS2Source:
    """Fake SemanticScholarSource that returns fixture data without HTTP calls."""

    def __init__(self):
        self.seed_papers = _load_seed_papers()
        self.all_citations = _load_all_citations()

    def resolve_to_seed(self, identifier):
        from paper_tracker.models import SeedPaper
        # Return the first seed paper from fixtures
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


def test_add_command():
    runner = CliRunner()
    db = _mock_db()
    fake_source = FakeS2Source()

    with patch("paper_tracker.cli.get_db", return_value=db), \
         patch("paper_tracker.cli.get_source", return_value=fake_source):
        result = runner.invoke(cli, ["add", "DOI:10.1109/TPAMI.2024.3363780"])

    assert result.exit_code == 0
    assert "Added:" in result.output
    assert "Hilbert Curve Projection Distance" in result.output
    db.real_close()


def test_list_command_empty():
    runner = CliRunner()
    db = _mock_db()

    with patch("paper_tracker.cli.get_db", return_value=db):
        result = runner.invoke(cli, ["list"])

    assert result.exit_code == 0
    assert "No seed papers" in result.output
    db.real_close()


def test_list_command_with_seeds():
    runner = CliRunner()
    db = _mock_db()
    fake_source = FakeS2Source()

    with patch("paper_tracker.cli.get_db", return_value=db), \
         patch("paper_tracker.cli.get_source", return_value=fake_source):
        runner.invoke(cli, ["add", "DOI:10.1109/TPAMI.2024.3363780"])

    with patch("paper_tracker.cli.get_db", return_value=db):
        result = runner.invoke(cli, ["list"])

    assert result.exit_code == 0
    assert "Hilbert Curve Projection Distance" in result.output
    db.real_close()


def test_sweep_command():
    runner = CliRunner()
    db = _mock_db()
    fake_source = FakeS2Source()

    with patch("paper_tracker.cli.get_db", return_value=db), \
         patch("paper_tracker.cli.get_source", return_value=fake_source):
        runner.invoke(cli, ["add", "DOI:10.1109/TPAMI.2024.3363780"])

    with patch("paper_tracker.cli.get_db", return_value=db), \
         patch("paper_tracker.cli.get_source", return_value=fake_source):
        result = runner.invoke(cli, ["sweep"])

    assert result.exit_code == 0
    assert "Paper Tracker Sweep Report" in result.output
    assert "New papers:" in result.output
    db.real_close()
