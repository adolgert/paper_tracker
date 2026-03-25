from datetime import datetime, timezone

from paper_tracker.db import Database
from paper_tracker.models import CandidatePaper, SeedPaper


def test_add_and_list_seeds(db: Database):
    seed = SeedPaper(
        canonical_id="CorpusID:123",
        title="Test Paper",
        doi="10.1234/test",
        authors=["Alice", "Bob"],
        year=2023,
    )
    db.add_seed(seed)
    seeds = db.list_seeds()
    assert len(seeds) == 1
    assert seeds[0].canonical_id == "CorpusID:123"
    assert seeds[0].title == "Test Paper"
    assert seeds[0].authors == ["Alice", "Bob"]


def test_remove_seed(db: Database):
    seed = SeedPaper(canonical_id="CorpusID:123", title="Test Paper")
    db.add_seed(seed)
    assert len(db.list_seeds()) == 1

    assert db.remove_seed("CorpusID:123") is True
    assert len(db.list_seeds()) == 0

    # Removing again returns False
    assert db.remove_seed("CorpusID:123") is False


def test_get_seed(db: Database):
    seed = SeedPaper(canonical_id="CorpusID:123", title="Test Paper")
    db.add_seed(seed)
    found = db.get_seed("CorpusID:123")
    assert found is not None
    assert found.title == "Test Paper"

    assert db.get_seed("CorpusID:999") is None


def test_mark_seen_and_is_seen(db: Database):
    cand = CandidatePaper(
        canonical_id="CorpusID:456",
        title="Citing Paper",
        source="semantic_scholar_citations",
        seed_citations=["CorpusID:123"],
        co_citation_count=1,
    )
    assert db.is_seen("CorpusID:456") is False
    db.mark_seen(cand)
    assert db.is_seen("CorpusID:456") is True


def test_filter_unseen(db: Database):
    # Add a seed and mark one paper as seen
    seed = SeedPaper(canonical_id="CorpusID:123", title="Seed")
    db.add_seed(seed)

    seen = CandidatePaper(canonical_id="CorpusID:1", title="Seen Paper")
    db.mark_seen(seen)

    candidates = [
        CandidatePaper(canonical_id="CorpusID:1", title="Seen Paper"),
        CandidatePaper(canonical_id="CorpusID:2", title="New Paper"),
        CandidatePaper(canonical_id="CorpusID:123", title="Seed itself"),  # should be filtered
    ]
    unseen = db.filter_unseen(candidates)
    assert len(unseen) == 1
    assert unseen[0].canonical_id == "CorpusID:2"


def test_add_seed_replaces_removed(db: Database):
    seed = SeedPaper(canonical_id="CorpusID:123", title="Paper v1")
    db.add_seed(seed)
    db.remove_seed("CorpusID:123")
    assert len(db.list_seeds()) == 0

    seed2 = SeedPaper(canonical_id="CorpusID:123", title="Paper v1 re-added")
    db.add_seed(seed2)
    seeds = db.list_seeds()
    assert len(seeds) == 1
    assert seeds[0].title == "Paper v1 re-added"
