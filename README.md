# Paper Tracker

A CLI tool that surfaces new papers relevant to your research area by tracking forward citations, authors, and other signals. It fetches candidates from Semantic Scholar, deduplicates against previously seen work, classifies relevance using an LLM, and produces a Markdown report.

## Install

```bash
pip install -e .
```

For PDF downloads via institutional proxy (optional):

```bash
pip install playwright
playwright install firefox
```

## Quick Start

```bash
# Add a few seed papers that define your research area
papertracker add ARXIV:2305.16264
papertracker add DOI:10.1109/TPAMI.2024.3363780
papertracker add CorpusID:258888192

# Verify
papertracker list

# Run a citation sweep (prints Markdown report to stdout)
papertracker sweep
```

This fetches all papers that cite your seeds from Semantic Scholar, deduplicates, and reports what's new. No API keys required for basic usage.

## Configuration

All configuration is via environment variables. Set them in your shell or a `.env` file.

### Required for classification

| Variable | Description | Example |
|---|---|---|
| `LLM_API_KEY` | API key for your LLM endpoint | `sk-...` |
| `PAPER_TRACKER_AREA` | Plain-text description of your research area | `"Hilbert curve encoding/decoding algorithms"` |

### Optional

| Variable | Description | Default |
|---|---|---|
| `S2_API_KEY` | Semantic Scholar API key (higher rate limits) | unauthenticated (1 req/sec) |
| `LLM_API_BASE` | OpenAI-compatible API endpoint | `https://api.openai.com/v1` |
| `LLM_MODEL` | Model name | `gpt-4o-mini` |
| `PAPER_TRACKER_PROMPT` | Path to a custom classification prompt file | built-in default |
| `PAPER_TRACKER_PDF_DIR` | Directory for PDF downloads and bucket organization | disabled |
| `PAPER_TRACKER_DB` | Path to SQLite database | `paper_tracker.db` |

### Example: full setup

```bash
export S2_API_KEY=your-s2-key
export LLM_API_KEY=sk-your-openai-key
export LLM_MODEL=gpt-4o-mini
export PAPER_TRACKER_AREA="Hilbert curve encoding/decoding algorithms and space-filling curve indexing"
export PAPER_TRACKER_PDF_DIR=~/papers
export PAPER_TRACKER_DB=~/paper_tracker.db
```

## Commands

### Seed papers

```bash
papertracker add <identifier>      # Add a seed paper (DOI:, ARXIV:, CorpusID:)
papertracker list                  # List seed papers
papertracker promote <canonical_id> # Promote a seen paper to seed list
```

### Author tracking

```bash
papertracker add-author <id>       # Track an author (S2 ID or ORCID:...)
papertracker list-authors          # List tracked authors
```

### Sweep

```bash
papertracker sweep                          # Basic citation sweep
papertracker sweep --include-authors        # Include tracked author papers
papertracker sweep --no-classify            # Skip LLM classification
papertracker sweep --no-download            # Skip PDF downloads
papertracker sweep --since-year 2023        # Only candidates from 2023+
```

### Review and feedback

```bash
papertracker review                         # Show all classified papers
papertracker review --bucket core           # Filter by bucket
papertracker review --since 2025-01-01      # Filter by date
papertracker reject <canonical_id>          # Mark as not relevant
```

### Analysis

```bash
papertracker stats                          # Sweep stats and per-seed noise breakdown
papertracker reclassify                     # Re-run classifier with updated prompt
papertracker reclassify --bucket incidental # Re-classify only incidental papers
papertracker compare --count 10             # Interactive pairwise comparison session
```

## Classification

When `LLM_API_KEY` is set, the sweep classifies each new paper into:

- **core** — directly advances your research area
- **adjacent** — related work, not central
- **incidental** — cites your seeds for background only

The classifier works against any OpenAI-compatible chat API (OpenAI, Claude via proxy, local vLLM, etc.). Set `LLM_API_BASE` to point at your endpoint.

### Custom prompts

Copy and edit the default prompt:

```bash
cp paper_tracker/prompts/classify_v1.txt my_prompt.txt
# edit my_prompt.txt
export PAPER_TRACKER_PROMPT=my_prompt.txt
```

All classifications are logged with prompt version hashes so you can track which prompt produced which results.

## PDF organization

When `PAPER_TRACKER_PDF_DIR` is set, downloaded PDFs are organized by classification bucket and discovery date:

```
~/papers/
  core/2025/03/CorpusID_12345.pdf
  adjacent/2025/03/CorpusID_67890.pdf
  incidental/2025/03/CorpusID_11111.pdf
```

Moving a PDF between bucket directories serves as feedback — the next sweep detects the move and records it for prompt tuning.

## Running tests

```bash
pip install pytest
pytest
```

Tests use in-memory SQLite and real Semantic Scholar API fixtures (no network calls).

## Scheduling

The tool is stateless between runs (all state in SQLite). Schedule with cron:

```
# Weekly sweep, Sundays at 8am
0 8 * * 0 cd /path/to/project && papertracker sweep >> ~/paper_report.md
```
