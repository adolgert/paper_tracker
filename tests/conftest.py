import json
from pathlib import Path

import pytest

from paper_tracker.db import Database
from paper_tracker.models import SeedPaper

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture
def db():
    database = Database(":memory:")
    yield database
    database.close()


@pytest.fixture
def s2_paper_fixture():
    with open(FIXTURES / "s2_paper_2305.16264.json") as f:
        return json.load(f)


@pytest.fixture
def s2_citations_fixture():
    with open(FIXTURES / "s2_citations_2305.16264.json") as f:
        return json.load(f)


@pytest.fixture
def seed_papers_fixture():
    with open(FIXTURES / "s2_seed_papers.json") as f:
        return json.load(f)


@pytest.fixture
def all_citations_fixture():
    with open(FIXTURES / "s2_all_citations.json") as f:
        return json.load(f)


def _s2_to_seed(data: dict) -> SeedPaper:
    ext = data.get("externalIds", {})
    corpus_id = ext.get("CorpusId")
    canonical = (
        f"CorpusID:{corpus_id}" if corpus_id
        else f"DOI:{ext['DOI']}" if ext.get("DOI")
        else f"ARXIV:{ext['ArXiv']}" if ext.get("ArXiv")
        else data["paperId"]
    )
    return SeedPaper(
        canonical_id=canonical,
        title=data.get("title", ""),
        doi=ext.get("DOI"),
        arxiv_id=ext.get("ArXiv"),
        s2_corpus_id=str(corpus_id) if corpus_id else None,
        authors=[a.get("name", "") for a in data.get("authors", [])],
        venue=data.get("venue") or None,
        year=data.get("year"),
        abstract=data.get("abstract"),
    )


@pytest.fixture
def hilbert_seeds(seed_papers_fixture) -> list[SeedPaper]:
    return [_s2_to_seed(d) for d in seed_papers_fixture]
