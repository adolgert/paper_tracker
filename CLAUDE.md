# Paper Tracker

## Project Overview

A CLI tool that surfaces new papers relevant to a researcher's area of interest by tracking citations, authors, and other signals. See `paper-tracker-requirements.md` for the full requirements, architecture, and build plan.

## Build Plan

The project is built in three phases (skateboard → bike → car). See the "Incremental Build Plan" section of the requirements doc for details.

**Phase 1 (current):** Semantic Scholar forward citations, deduplication, seed list management, CLI (`add`, `list`, `sweep`). No LLM, no PDF download.

## Architecture

- Protocol-based boundaries: `PaperSource`, `PdfFetcher`, `Classifier` — see "Component Architecture" in requirements
- All state in SQLite
- Signal sources are pluggable — each implements a common interface
- Test fixtures generated from real Semantic Scholar API responses

## Tech Stack

- Python 3.12+, SQLite
- httpx for HTTP, click for CLI
- pytest for testing
- Playwright for browser-based PDF download (later phases)

## Conventions

- Tests in `tests/` with fixtures in `tests/fixtures/`
- Mock external boundaries (APIs, LLM) using protocol implementations
- In-memory SQLite for test isolation
- Package name: `paper_tracker`
