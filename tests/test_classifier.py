from paper_tracker.classifier import _build_prompt, _parse_response
from paper_tracker.models import CandidatePaper, SeedPaper


def test_build_prompt_with_citations():
    seed = SeedPaper(canonical_id="CorpusID:123", title="Seed Paper About Hilbert Curves")
    paper = CandidatePaper(
        canonical_id="CorpusID:456",
        title="New Hilbert Paper",
        authors=["Alice"],
        year=2024,
        abstract="We improve Hilbert curve encoding.",
        seed_citations=["CorpusID:123"],
        co_citation_count=1,
    )
    prompt = _build_prompt(paper, [seed], "Hilbert curve algorithms", "{area_description}\n{title}\n{authors}\n{year}\n{venue}\n{abstract}\n{citation_context}")

    assert "Hilbert curve algorithms" in prompt
    assert "New Hilbert Paper" in prompt
    assert "Seed Paper About Hilbert Curves" in prompt
    assert "1 of your seed papers" in prompt


def test_build_prompt_no_citations():
    paper = CandidatePaper(
        canonical_id="CorpusID:456",
        title="Unrelated Paper",
        seed_citations=[],
        co_citation_count=0,
    )
    prompt = _build_prompt(paper, [], "Hilbert curves", "{citation_context}")
    assert "No citation overlap" in prompt


def test_build_prompt_missing_abstract():
    paper = CandidatePaper(
        canonical_id="CorpusID:456",
        title="No Abstract Paper",
        abstract=None,
    )
    prompt = _build_prompt(paper, [], "test", "{abstract}")
    assert "Not available" in prompt


def test_parse_response_plain_json():
    result = _parse_response('{"bucket": "core", "confidence": "high", "rationale": "directly relevant"}')
    assert result["bucket"] == "core"
    assert result["confidence"] == "high"


def test_parse_response_markdown_fenced():
    text = """```json
{"bucket": "adjacent", "confidence": "medium", "rationale": "somewhat related"}
```"""
    result = _parse_response(text)
    assert result["bucket"] == "adjacent"


def test_parse_response_whitespace():
    result = _parse_response('  \n{"bucket": "incidental", "confidence": "low", "rationale": "noise"}\n  ')
    assert result["bucket"] == "incidental"
