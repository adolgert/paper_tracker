# Paper Tracker: Requirements Document

## Problem Statement

A researcher needs to stay current with developments across a broadly-defined area spanning CS, ML, and AI. The area is defined by a set of 20–100 seed papers and a set of known authors. New relevant work appears across arXiv, conferences, and journals — no single venue covers it. Manual monitoring does not scale, and naive citation alerts produce too much noise because many citations are incidental.

The system must surface new papers that substantively advance work in the defined area, suppress noise from incidental references, and run unattended on a schedule.

## System Overview

A CLI tool that pulls candidate papers from multiple signal sources, deduplicates against previously seen work, classifies each candidate using an LLM, auto-downloads available PDFs, and produces a summary report for human review. The researcher closes the loop by promoting relevant papers into the seed list.

## Functional Requirements

### F1. Seed List Management

- Maintain a list of seed papers identified by DOI, arXiv ID, or Semantic Scholar corpus ID.
- Maintain a list of tracked authors identified by Semantic Scholar author ID and optionally ORCID.
- Support CLI commands: `add`, `remove`, `list`, `import` (from BibTeX or CSV).
- Store metadata (title, authors, venue, year, abstract) alongside identifiers.
- Seed list changes should be versioned or logged so the researcher can understand how the tracked area has evolved.

### F2. Signal Sources (Pluggable)

Each signal source implements a common interface: given the current seed list and configuration, return a list of candidate papers with metadata (title, abstract, authors, venue, year, identifiers, and provenance — which signal source found it and why).

#### F2a. Forward Citation Tracking (primary)

- For each seed paper, fetch all papers that cite it.
- Record which seed papers each candidate cites and how many (co-citation count).
- Higher co-citation count is a stronger relevance signal; pass this to the classifier.

#### F2b. Author Tracking

- For each tracked author, fetch papers published since last check.
- Use Semantic Scholar author IDs (resolved from ORCID or disambiguated during setup) to avoid name collision.
- Author-sourced candidates skip citation co-occurrence scoring but carry "tracked author" provenance.

#### F2c. Venue Monitoring (future)

- Given a list of venues (conference series, journals), fetch recently published papers.
- Filter by arXiv categories or venue name.
- Not required for v1 but the interface should accommodate it.

#### F2d. Embedding Similarity on New Submissions (future)

- Pull daily arXiv submissions from configured categories.
- Rank by embedding similarity to seed paper abstracts.
- Not required for v1 but the interface should accommodate it.

### F3. Deduplication

- Assign each paper a canonical ID (Semantic Scholar corpus ID preferred, falling back to DOI or arXiv ID).
- Maintain a `seen_papers` table. Any paper already in this table is skipped.
- Papers are inserted into `seen_papers` after classification, regardless of relevance verdict — we don't want to re-evaluate rejects every run.

### F4. LLM Classification

- For each unseen candidate, send the LLM:
  - The paper's title and abstract (or extracted text summary if abstract is unavailable and PDF was downloaded).
  - Which seed papers it cites and how many (if from citation source).
  - A researcher-written description of the area of interest (stored in config).
  - Provenance metadata (which signal source, tracked author, etc.).
- The LLM returns a structured response:
  - **Bucket**: `core` | `adjacent` | `incidental`
  - **Confidence**: `high` | `medium` | `low`
  - **Rationale**: one sentence explaining the classification.
- Store all classifications in the database for later review and prompt tuning.
- The classification prompt is a first-class configuration artifact. It will need iterative tuning and should be stored in a versioned file, not buried in code.

### F5. PDF Acquisition

- Attempt download in order: arXiv PDF (deterministic URL from arXiv ID), open-access URL from Semantic Scholar metadata, institutional proxy.
- For papers missing abstracts: download PDF first, extract first ~2 pages of text, use that as input to the classifier instead of the abstract.
- Store PDFs in a configurable local directory, named by canonical ID.
- Log download failures. Do not retry failed downloads on subsequent runs unless explicitly asked.
- Respect rate limits and robots.txt. Do not use scraping tools or grey-market sources.

### F6. Reporting

- After each run, produce a Markdown summary:
  - New `core` papers with title, authors, venue, rationale, and download status.
  - New `adjacent` papers (condensed listing).
  - Statistics: total candidates found, new vs. seen, classification breakdown.
- Optionally send summary via email or write to a file.

### F7. Feedback Loop

- CLI command to promote a paper from results to the seed list.
- CLI command to mark a paper as "not relevant" (so the researcher can later review false positives and tune the prompt).
- CLI command to add a new author to the tracked list (with ORCID or name + disambiguation).
- File-system feedback: detect when the researcher moves a PDF to a different bucket directory and record the correction.
- Pairwise comparison TUI (Phase 3): present two papers side by side, researcher picks which is more relevant. Accumulates high-quality labels for prompt tuning and scoring models.

### F8. Scheduling

- The tool itself is stateless between runs (all state in SQLite). Scheduling is external (cron, launchd, systemd timer).
- Target cadence: weekly initially, daily if precision is sufficient.
- A run with 100 seed papers should complete in under 30 minutes including API calls and LLM classification, assuming reasonable network and LLM latency.

## Non-Functional Requirements

### N1. LLM Backend Flexibility

- The classifier must work against any OpenAI-compatible chat API endpoint.
- At work: local vLLM serving gpt-oss-120b.
- At home: Claude API or Gemini API.
- Configuration: endpoint URL, model name, API key (optional), max concurrent requests.

### N2. Portability

- Must run on both macOS (M-series) and Linux (x86_64).
- Python 3.11+ with minimal dependencies. SQLite for storage.
- No Docker required for the tool itself (though the researcher may choose to containerize).

### N3. Rate Limit Handling

- Semantic Scholar: 1 req/sec unauthenticated, 10 req/sec with API key. The tool must respect this, back off on 429s, and resume.
- arXiv: bulk API has undocumented but real rate limits. Be conservative (1 req/3 sec).
- LLM endpoint: configurable concurrency cap.

### N4. Idempotency

- Running the tool twice in a row should produce no new output (all candidates already in `seen_papers`).
- Interrupted runs should be resumable — write `seen_papers` entries as they are processed, not in a batch at the end.

## Data Model (SQLite)

```
seed_papers (
    canonical_id TEXT PRIMARY KEY,
    doi TEXT,
    arxiv_id TEXT,
    s2_corpus_id TEXT,
    title TEXT,
    authors TEXT,        -- JSON array
    venue TEXT,
    year INTEGER,
    abstract TEXT,
    added_at TIMESTAMP,
    removed_at TIMESTAMP NULL
)

tracked_authors (
    s2_author_id TEXT PRIMARY KEY,
    orcid TEXT,
    name TEXT,
    added_at TIMESTAMP
)

seen_papers (
    canonical_id TEXT PRIMARY KEY,
    doi TEXT,
    arxiv_id TEXT,
    s2_corpus_id TEXT,
    title TEXT,
    authors TEXT,
    venue TEXT,
    year INTEGER,
    abstract TEXT,
    first_seen_at TIMESTAMP,
    source TEXT,          -- which signal source found it
    seed_citations TEXT,  -- JSON: which seed papers it cites
    co_citation_count INTEGER
)

classifications (
    canonical_id TEXT PRIMARY KEY REFERENCES seen_papers,
    bucket TEXT,          -- core | adjacent | incidental
    confidence TEXT,      -- high | medium | low
    rationale TEXT,
    prompt_version TEXT,  -- links to which prompt was used
    model TEXT,
    classified_at TIMESTAMP
)

downloads (
    canonical_id TEXT PRIMARY KEY REFERENCES seen_papers,
    pdf_path TEXT,
    source_url TEXT,
    status TEXT,          -- success | failed | skipped
    attempted_at TIMESTAMP
)

user_feedback (
    canonical_id TEXT PRIMARY KEY REFERENCES seen_papers,
    action TEXT,          -- promoted | rejected | deferred
    acted_at TIMESTAMP
)
```

## Risks and Failure Modes

### R1. Semantic Scholar Coverage Gaps

Semantic Scholar is excellent for CS/ML but is not exhaustive. Some journal papers take weeks or months to appear. Workshop papers and technical reports may never appear. Citation links can lag behind publication by weeks. There is no fix for this other than adding supplementary signal sources over time.

### R2. API Instability

Semantic Scholar's API has had outages and breaking changes in the past. The tool should fail gracefully (log errors, continue with partial results) rather than crash. Pin the API version in requests where possible.

### R3. Classification Prompt Quality

This is the highest-risk component. A prompt that is too broad will flood the researcher with noise. A prompt that is too narrow will miss relevant adjacent work. The prompt will need several iterations of tuning based on reviewing false positives and false negatives. The system should make this tuning easy by logging all decisions with rationale and linking them to prompt versions.

Initial prompt design considerations:
- The area description must be specific enough to distinguish "multi-object tracking research" from "a paper that happens to use a tracking benchmark as an evaluation."
- Co-citation count should be surfaced to the LLM as a feature: "This paper cites 5 of your seed papers" is strong evidence of core relevance.
- The LLM will have a bias toward classifying things as relevant (it tends to be agreeable). The prompt should explicitly instruct it to be skeptical and should provide examples of incidental citations.

### R4. Abstract Availability

Semantic Scholar is missing abstracts for a non-trivial fraction of papers (estimated 10–20% in CS). For these papers, the fallback is to download the PDF and extract text. This adds latency and complexity. If the PDF is also unavailable, the classifier is working from title alone, which is unreliable. These papers should be flagged for manual review.

### R5. PDF Download Legality and Availability

Restricting downloads to arXiv (open access by design), Semantic Scholar's open-access URLs (which link to publisher-authorized OA versions), and institutional proxy access (which the researcher is licensed to use) keeps this legal. But many papers will simply not be downloadable through these channels. The tool should clearly report what it couldn't get and why.

We can use a pre-authenticated browser, such as Firefox or Chrome because I have CMU authentication that uses Duo Mobile, and that authentication lasts a month.

### R6. Scale Creep

At 100 seed papers with an average of, say, 50 new citations each per year, the weekly candidate volume is manageable (~100 papers/week). But if the seed list grows to 500 papers, or if popular papers accumulate thousands of citations, the volume could become problematic both for API rate limits and LLM cost/time. The system should track and report candidate volumes per run so the researcher can see this coming.

### R7. Author Disambiguation

Even with ORCID, some authors don't have one. Semantic Scholar's author disambiguation is decent but not perfect. Tracking a common name without a stable ID could introduce false candidates. Require Semantic Scholar author ID resolution during setup and flag ambiguous cases.

### R8. Stale Seed Papers

Very old or very highly-cited seed papers will generate enormous numbers of citations, most of which are noise. The tool should support per-paper citation date filtering (e.g., only citations from the last N months) and possibly automatic demotion of seeds that generate too much noise relative to signal.

## Technology Dependencies

| Component | Technology | Risk Level | Notes |
|---|---|---|---|
| Citation data | Semantic Scholar API | Medium | Free, good CS coverage, but has had outages and lag |
| Author data | Semantic Scholar + ORCID | Low | ORCID is stable; S2 author disambiguation is imperfect |
| Local storage | SQLite | Very low | Stdlib, no server, trivially portable |
| PDF download | arXiv, S2 OA links, institutional proxy | Low | Legal and reliable for OA; gaps for paywalled work |
| PDF text extraction | PyMuPDF (fitz) or pdfplumber | Low | Mature libraries, handle most PDFs |
| PDF downloading | Playwright | Low | Mature |
| LLM classification | OpenAI-compatible API (vLLM / Claude / Gemini) | Medium | Depends on model quality and endpoint availability |
| HTTP client | httpx | Very low | Async support, good retry handling |
| CLI framework | click or typer | Very low | |
| TUI framework | Textual | Low | For pairwise comparison interface (Phase 3) |
| Prompt optimization | DSPy | Low | For automated prompt tuning (Phase 3), requires labeled data |
| Scheduling | cron / launchd | Very low | External to the tool |

## Example Use Cases

### UC1: Weekly Citation Sweep

Researcher runs `papertracker sweep`. The tool fetches citations for all 75 seed papers from Semantic Scholar, finds 340 citing papers, determines 280 are already in `seen_papers`, classifies the remaining 60, labels 8 as `core` and 14 as `adjacent`, downloads 19 PDFs (3 unavailable), and writes a Markdown report. Elapsed time: ~15 minutes.

### UC2: Adding a Seed Paper

Researcher reads a relevant new paper and runs `papertracker add DOI:10.1234/example.2025.001`. The tool resolves the DOI through Semantic Scholar, fetches metadata, stores it in `seed_papers`. On the next sweep, citations to this paper are included.

### UC3: Prompt Tuning Session

Researcher reviews the last month's classifications and notices several `incidental` papers that were actually relevant (false negatives). She runs `papertracker review --bucket incidental --since 2025-02-01`, sees the list with rationale, and adjusts the area description in the config. She then runs `papertracker reclassify --since 2025-02-01` to re-evaluate recent papers with the updated prompt and compares results.

### UC4: Author Tracking

Researcher adds a prolific author: `papertracker add-author --orcid 0000-0001-2345-6789`. The tool resolves the ORCID to a Semantic Scholar author ID. On the next sweep, this author's recent papers are added to the candidate pool with `tracked_author` provenance.

### UC5: Noise Investigation

After a few months, the weekly sweep starts surfacing 200+ candidates. Researcher runs `papertracker stats` and sees that one seed paper (a widely-cited survey) is responsible for 60% of candidates, with only 2% classified as `core`. She sets a per-paper citation date window or removes it from the seed list.

## Incremental Build Plan

The system is designed as composable components, built in phases that each deliver usable value. Each phase is a working system, not a partial one.

### Phase 1: Skateboard — "Show me new papers citing my seeds"

Components:
- Paper identity & storage (SQLite schema, seed list CRUD via CLI)
- Semantic Scholar forward citation source
- Deduplication against seen_papers
- CLI: `add`, `list`, `sweep` (sweep prints new candidates to stdout as a Markdown report)
- No LLM classification, no PDF download

Value: Replaces manual Google Scholar alert checking. The researcher sees all new citing papers, unfiltered, and decides relevance manually. This validates the data pipeline and API integration before adding complexity.

### Phase 2: Bike — "Tell me which ones matter"

Components:
- LLM classifier with versioned prompt file
- Markdown report generation with bucket breakdown
- arXiv PDF download (deterministic URLs only — no auth needed)
- File-system feedback: PDFs organized by classification bucket, researcher moves misclassified files, system detects corrections on next run
- CLI: `review`, `promote`, `reject`

Value: Filters noise. Weekly digest is actionable without manually scanning all candidates.

### Phase 3: Car — "Cover my blind spots"

Components:
- Author tracking signal source
- Institutional proxy PDF download (Playwright with pre-authenticated browser session)
- Additional signal sources as plugins
- Pairwise comparison TUI for high-quality relevance feedback
- `stats`, `reclassify` commands
- Per-seed noise controls (citation date windows, automatic demotion of noisy seeds)
- DSPy prompt optimization using accumulated labeled data

Value: Broader coverage, better classification, less manual effort over time.

## Component Architecture

### Protocol-Based Boundaries

Each external boundary is defined as a Python protocol. The orchestrator depends on protocols, not implementations. This enables testing with mocks and swapping implementations.

```python
class PaperSource(Protocol):
    """Discovers candidate papers from an external source."""
    def fetch(self, seeds: list[SeedPaper], since: datetime) -> list[CandidatePaper]: ...

class PdfFetcher(Protocol):
    """Attempts to download a PDF for a paper."""
    def fetch(self, paper: CandidatePaper) -> PdfResult: ...

class Classifier(Protocol):
    """Classifies a paper's relevance to the research area."""
    def classify(self, paper: CandidatePaper, context: ClassificationContext) -> Classification: ...
```

The orchestrator composes these:

```python
def sweep(source: PaperSource, dedup: SeenStore, classifier: Classifier,
          fetcher: PdfFetcher, seeds: list[SeedPaper], since: datetime) -> RunReport:
    candidates = source.fetch(seeds, since)
    new = dedup.filter_unseen(candidates)
    for paper in new:
        classification = classifier.classify(paper, ...)
        pdf = fetcher.fetch(paper)
        dedup.mark_seen(paper, classification)
    return build_report(...)
```

### Signal Source Plugin Interface

Each signal source implements `PaperSource.fetch()` and is fully self-contained — it manages its own API client, rate limiting, and pagination. The orchestrator only calls `fetch()` and receives a list of `CandidatePaper`.

Different sources provide different context. The `CandidatePaper` structure includes a flexible `provenance` field (dict/JSON) rather than a universal schema. Citation sources populate `seed_citations` and `co_citation_count`; author sources populate `tracked_author`; venue sources populate `venue_match`. The classifier receives whatever provenance the source provides.

### Testing Strategy

Tests use mock implementations of each protocol. External boundaries (APIs, file system, LLM) are replaced with deterministic fixtures.

**Database:** Each test gets a fresh in-memory SQLite database (`sqlite3.connect(":memory:")`). No cleanup needed.

**Fixture data:** A small, realistic dataset stored as JSON in `tests/fixtures/`, generated from real Semantic Scholar API responses. This dataset includes ~5 seed papers and ~20 candidate papers with realistic field structure, including edge cases (missing abstracts, null venues, duplicate IDs).

**Mock implementations:**
- `MockPaperSource` loads candidates from fixture JSON
- `MockPdfFetcher` serves PDFs from a fixture directory, keyed by arXiv ID
- `MockClassifier` returns fixed classifications for deterministic pipeline testing

**Test levels:**
- Unit tests on each stage independently (dedup filtering, prompt assembly, report generation)
- Integration tests on the full pipeline (load fixtures, run sweep, assert report contents)
- Idempotency tests (run sweep twice on same db, assert second run produces nothing new)
- LLM prompt tests use recorded real responses for replay

## Relevancy Classification Strategy

Classification quality is the highest-risk, highest-value component. The strategy is to start simple and accumulate labeled data that enables progressively better approaches.

### Phase 2a: LLM Classification with Hand-Tuned Prompt

The initial classifier uses a hand-written prompt stored as a versioned file. The prompt includes the researcher's area description, co-citation count, and provenance metadata. All classifications are logged with rationale and prompt version for later analysis.

### Phase 2b: File-System Feedback

PDFs are organized into directories by classification bucket (`core/`, `adjacent/`, `incidental/`), further organized by year and month of discovery. When the researcher moves a file to a different bucket directory, the system detects the discrepancy on the next run and records it as a label correction in `user_feedback`.

This requires no new UI. Corrections happen naturally during reading. It also supports sharing with colleagues — "here's the core/ folder, tell me if anything is misclassified."

Limitations: coarse signal (moved, but why?), only captures errors the researcher notices, doesn't help with papers never opened.

### Phase 3a: Pairwise Comparison TUI

A TUI (built with Textual or similar) presents two papers side by side and asks the researcher to choose which is more relevant. This produces the highest-quality signal:

- Humans are much better at "A or B?" than absolute rating
- Avoids scale calibration problems
- Each judgment is low cognitive load — 50 comparisons in 10 minutes
- Results feed into Bradley-Terry or Elo models for continuous relevance scoring
- Works over SSH

The system selects pairs strategically: papers where the LLM is uncertain (active learning), or papers near the boundary between buckets. This focuses the researcher's time where it has the most impact.

After each weekly sweep, the system presents 10–20 pairs. This accumulates a high-quality labeled dataset over weeks.

### Phase 3b: DSPy Prompt Optimization

After accumulating several months of labels from file-system feedback and pairwise comparisons (50–100+ labeled papers), use DSPy to systematically search for prompt variants that reproduce the researcher's labels. This is a batch improvement step, not part of the core loop.

### Phase 3c: Lightweight Scoring Model

With enough labeled data, train a simple model (logistic regression on embeddings + co-citation features) as a pre-filter. High-scoring papers skip LLM classification and go directly to core. Low-scoring papers are skipped. The LLM only classifies the ambiguous middle — reducing cost and focusing its attention.

### Data Model Extension for Pairwise Comparisons

```
pairwise_comparisons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_a_id TEXT REFERENCES seen_papers,
    paper_b_id TEXT REFERENCES seen_papers,
    winner TEXT,          -- 'a' | 'b' | 'skip'
    compared_at TIMESTAMP
)
```

## Open Questions

1. **Output format**: Is a Markdown file sufficient, or would an RSS feed, email digest, or web dashboard be worth building? Start with Markdown so we can see what is important to read.
2. **Multi-user**: Is this single-user only, or might collaborators want to share a seed list and see the same reports? Single user for now.
3. **Paper storage**: Should downloaded PDFs be organized into a reference manager (Zotero, etc.) automatically, or is a flat directory sufficient? Put them in a sub-directory organized by relevancy for low, medium, high. Within each of those directories, organize by year and month of discovery of the paper. Moving files between bucket directories serves as a feedback signal for classification corrections.
4. **LLM cost at home**: Claude API or Gemini API calls for classification aren't free. At ~60 papers/week with title+abstract, the cost is negligible (<$0.10/week on Claude Sonnet). But if abstracts are missing and full paper text is sent, costs increase. Worth capping input tokens per classification? Good consideration. I'm hoping to move this to local LLMs, so defer worrying about this. Let's start with a strong LLM, focus on what we want, and then move to a lower cost LLM.
5. **Prompt bootstrapping**: Should the system include a "calibration" mode where it presents the researcher with N papers and asks for manual core/adjacent/incidental labels to seed few-shot examples in the prompt? We have the original corpus of papers. We can use those for bootstrapping.
