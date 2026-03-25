from paper_tracker.sources import _extract_candidate, resolve_paper_id


def test_resolve_paper_id_doi():
    assert resolve_paper_id("DOI:10.1234/test") == "DOI:10.1234/test"
    assert resolve_paper_id("10.1234/test") == "DOI:10.1234/test"


def test_resolve_paper_id_arxiv():
    assert resolve_paper_id("ARXIV:2305.16264") == "ARXIV:2305.16264"
    assert resolve_paper_id("arXiv:2305.16264") == "arXiv:2305.16264"
    assert resolve_paper_id("2305.16264") == "ARXIV:2305.16264"


def test_resolve_paper_id_corpus():
    assert resolve_paper_id("CorpusID:12345") == "CorpusID:12345"
    assert resolve_paper_id("S2:12345") == "CorpusID:12345"


def test_extract_candidate_from_fixture(s2_citations_fixture):
    data = s2_citations_fixture["data"]
    seed_id = "CorpusID:258888192"
    candidates = []
    for item in data:
        cand = _extract_candidate(item, seed_id)
        if cand is not None:
            candidates.append(cand)

    assert len(candidates) > 0
    for c in candidates:
        assert c.canonical_id
        assert c.title
        assert c.source == "semantic_scholar_citations"
        assert seed_id in c.seed_citations


def test_extract_candidate_missing_title():
    item = {"citingPaper": {"title": None, "externalIds": {"CorpusId": 999}}}
    assert _extract_candidate(item, "seed1") is None


def test_extract_candidate_no_ids():
    item = {"citingPaper": {"title": "Some Paper", "externalIds": {}}}
    assert _extract_candidate(item, "seed1") is None
