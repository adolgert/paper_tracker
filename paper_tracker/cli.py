from __future__ import annotations

import os
import sys
from datetime import datetime
from pathlib import Path

import click

from paper_tracker.db import Database
from paper_tracker.pipeline import format_report, reclassify, sweep
from paper_tracker.sources import SemanticScholarAuthorSource, SemanticScholarSource


def get_db() -> Database:
    path = os.environ.get("PAPER_TRACKER_DB", "paper_tracker.db")
    return Database(path)


def get_source() -> SemanticScholarSource:
    api_key = os.environ.get("S2_API_KEY")
    return SemanticScholarSource(api_key=api_key)


def get_author_source() -> SemanticScholarAuthorSource:
    api_key = os.environ.get("S2_API_KEY")
    return SemanticScholarAuthorSource(api_key=api_key)


def get_classifier():
    from paper_tracker.classifier import LLMClassifier

    api_base = os.environ.get("LLM_API_BASE", "https://api.openai.com/v1")
    api_key = os.environ.get("LLM_API_KEY", "")
    model = os.environ.get("LLM_MODEL", "gpt-4o-mini")
    area_desc = os.environ.get("PAPER_TRACKER_AREA", "")
    prompt_path = os.environ.get("PAPER_TRACKER_PROMPT")

    if not api_key:
        return None

    return LLMClassifier(
        api_base=api_base,
        api_key=api_key,
        model=model,
        area_description=area_desc,
        prompt_path=Path(prompt_path) if prompt_path else None,
    )


def get_pdf_fetcher():
    from paper_tracker.pdf import ArxivPdfFetcher

    pdf_dir = os.environ.get("PAPER_TRACKER_PDF_DIR")
    if not pdf_dir:
        return None
    return ArxivPdfFetcher(output_dir=Path(pdf_dir))


def get_pdf_base_dir() -> Path | None:
    pdf_dir = os.environ.get("PAPER_TRACKER_PDF_DIR")
    return Path(pdf_dir) if pdf_dir else None


@click.group()
def cli() -> None:
    """Paper Tracker: surface new papers citing your seed papers."""


# --- Seed paper commands ---


@cli.command()
@click.argument("identifier")
def add(identifier: str) -> None:
    """Add a seed paper by DOI, arXiv ID, or S2 corpus ID."""
    source = get_source()
    db = get_db()
    try:
        click.echo(f"Resolving {identifier} via Semantic Scholar...")
        seed = source.resolve_to_seed(identifier)
        db.add_seed(seed)
        click.echo(f"Added: {seed.title}")
        click.echo(f"  ID: {seed.canonical_id}")
        click.echo(f"  Authors: {', '.join(seed.authors[:5])}")
        if seed.year:
            click.echo(f"  Year: {seed.year}")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    finally:
        db.close()


@cli.command("list")
def list_seeds() -> None:
    """List all seed papers."""
    db = get_db()
    try:
        seeds = db.list_seeds()
        if not seeds:
            click.echo("No seed papers. Use 'papertracker add <identifier>' to add one.")
            return
        click.echo(f"Seed papers ({len(seeds)}):\n")
        for s in seeds:
            authors_str = ", ".join(s.authors[:3])
            if len(s.authors) > 3:
                authors_str += " et al."
            click.echo(f"  {s.canonical_id}")
            click.echo(f"    {s.title}")
            click.echo(f"    {authors_str} ({s.year or '?'})")
            click.echo()
    finally:
        db.close()


# --- Author tracking commands ---


@cli.command("add-author")
@click.argument("identifier")
def add_author(identifier: str) -> None:
    """Add a tracked author by S2 author ID or ORCID.

    Examples:
      papertracker add-author 12345678
      papertracker add-author ORCID:0000-0001-2345-6789
    """
    author_source = get_author_source()
    db = get_db()
    try:
        click.echo(f"Resolving author {identifier} via Semantic Scholar...")
        author = author_source.resolve_author(identifier)
        db.add_author(author)
        click.echo(f"Added author: {author.name}")
        click.echo(f"  S2 ID: {author.s2_author_id}")
        if author.orcid:
            click.echo(f"  ORCID: {author.orcid}")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    finally:
        db.close()


@cli.command("list-authors")
def list_authors() -> None:
    """List all tracked authors."""
    db = get_db()
    try:
        authors = db.list_authors()
        if not authors:
            click.echo("No tracked authors. Use 'papertracker add-author <id>' to add one.")
            return
        click.echo(f"Tracked authors ({len(authors)}):\n")
        for a in authors:
            orcid_str = f" (ORCID: {a.orcid})" if a.orcid else ""
            click.echo(f"  {a.s2_author_id} — {a.name}{orcid_str}")
    finally:
        db.close()


# --- Sweep ---


@cli.command()
@click.option("--since-year", type=int, default=None, help="Only include candidates published since this year.")
@click.option("--no-classify", is_flag=True, help="Skip LLM classification.")
@click.option("--no-download", is_flag=True, help="Skip PDF download.")
@click.option("--include-authors", is_flag=True, help="Include tracked author papers in sweep.")
def sweep_cmd(since_year: int | None, no_classify: bool, no_download: bool, include_authors: bool) -> None:
    """Run a citation sweep and report new papers."""
    source = get_source()
    db = get_db()
    try:
        since = datetime(since_year, 1, 1) if since_year else None
        classifier = None if no_classify else get_classifier()
        pdf_fetcher = None if no_download else get_pdf_fetcher()
        pdf_base_dir = None if no_download else get_pdf_base_dir()

        extra_sources = []
        if include_authors:
            authors = db.list_authors()
            if authors:
                author_source = get_author_source()

                class _AuthorAdapter:
                    """Adapts SemanticScholarAuthorSource to the PaperSource protocol."""
                    def __init__(self, src, tracked_authors):
                        self._src = src
                        self._authors = tracked_authors

                    def fetch(self, seeds, since=None):
                        return self._src.fetch_for_authors(self._authors, since=since)

                extra_sources.append(_AuthorAdapter(author_source, authors))

        if classifier:
            click.echo("Running sweep with LLM classification...")
        else:
            click.echo("Running sweep...")

        result = sweep(
            db, source,
            since=since,
            classifier=classifier,
            pdf_fetcher=pdf_fetcher,
            pdf_base_dir=pdf_base_dir,
            extra_sources=extra_sources or None,
        )
        report = format_report(result)
        click.echo(report)
    except Exception as e:
        click.echo(f"Error during sweep: {e}", err=True)
        sys.exit(1)
    finally:
        db.close()


cli.add_command(sweep_cmd, "sweep")


# --- Review & feedback ---


@cli.command()
@click.option("--bucket", type=click.Choice(["core", "adjacent", "incidental"]), default=None)
@click.option("--since", type=str, default=None, help="ISO date, e.g. 2025-01-01")
def review(bucket: str | None, since: str | None) -> None:
    """Review classified papers."""
    db = get_db()
    try:
        since_dt = datetime.fromisoformat(since) if since else None
        results = db.list_classifications(bucket=bucket, since=since_dt)
        if not results:
            click.echo("No classifications found matching filters.")
            return

        click.echo(f"Found {len(results)} classified papers:\n")
        for paper, cls in results:
            authors_str = ", ".join(paper.authors[:3])
            if len(paper.authors) > 3:
                authors_str += " et al."
            feedback = db.get_feedback(paper.canonical_id)
            feedback_str = f" [feedback: {feedback}]" if feedback else ""

            click.echo(f"  [{cls.bucket}/{cls.confidence}] {paper.title}")
            click.echo(f"    {authors_str} ({paper.year or '?'})")
            click.echo(f"    Rationale: {cls.rationale}")
            click.echo(f"    ID: {paper.canonical_id}{feedback_str}")
            click.echo()
    finally:
        db.close()


@cli.command()
@click.argument("canonical_id")
def promote(canonical_id: str) -> None:
    """Promote a seen paper to the seed list."""
    db = get_db()
    source = get_source()
    try:
        if not db.is_seen(canonical_id):
            click.echo(f"Paper {canonical_id} not found in seen papers.", err=True)
            sys.exit(1)
        click.echo(f"Resolving {canonical_id} via Semantic Scholar...")
        seed = source.resolve_to_seed(canonical_id)
        db.add_seed(seed)
        db.save_feedback(canonical_id, "promoted")
        click.echo(f"Promoted to seed: {seed.title}")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    finally:
        db.close()


@cli.command()
@click.argument("canonical_id")
def reject(canonical_id: str) -> None:
    """Mark a paper as not relevant (for prompt tuning)."""
    db = get_db()
    try:
        if not db.is_seen(canonical_id):
            click.echo(f"Paper {canonical_id} not found in seen papers.", err=True)
            sys.exit(1)
        db.save_feedback(canonical_id, "rejected")
        click.echo(f"Marked {canonical_id} as rejected.")
    finally:
        db.close()


# --- Stats & reclassify ---


@cli.command()
def stats() -> None:
    """Show sweep statistics and per-seed noise breakdown."""
    db = get_db()
    try:
        total = db.total_seen()
        cls_stats = db.classification_stats()
        comparisons = db.count_comparisons()

        click.echo("=== Paper Tracker Stats ===\n")
        click.echo(f"Total seen papers: {total}")
        click.echo(f"Seeds: {len(db.list_seeds())}")
        click.echo(f"Tracked authors: {len(db.list_authors())}")
        click.echo(f"Pairwise comparisons: {comparisons}")

        if cls_stats:
            click.echo("\nClassification breakdown:")
            for bucket in ("core", "adjacent", "incidental"):
                if bucket in cls_stats:
                    click.echo(f"  {bucket}: {cls_stats[bucket]}")

        noise = db.noise_stats()
        if noise:
            click.echo("\nPer-seed noise breakdown:")
            click.echo(f"  {'Seed':<50} {'Total':>6} {'Core':>6} {'Rate':>7}")
            click.echo(f"  {'-'*50} {'-'*6} {'-'*6} {'-'*7}")
            for cid, title, total_c, core_c, rate in noise:
                short_title = title[:48] + ".." if len(title) > 50 else title
                click.echo(f"  {short_title:<50} {total_c:>6} {core_c:>6} {rate:>6.1%}")
    finally:
        db.close()


@cli.command()
@click.option("--since", type=str, default=None, help="ISO date, e.g. 2025-01-01")
@click.option("--bucket", type=click.Choice(["core", "adjacent", "incidental"]), default=None)
def reclassify_cmd(since: str | None, bucket: str | None) -> None:
    """Re-classify papers with the current prompt/model."""
    classifier = get_classifier()
    if not classifier:
        click.echo("Error: LLM_API_KEY not set. Cannot reclassify without a classifier.", err=True)
        sys.exit(1)

    db = get_db()
    try:
        since_dt = datetime.fromisoformat(since) if since else None
        click.echo("Reclassifying papers...")
        result = reclassify(db, classifier, since=since_dt, bucket=bucket)
        click.echo(f"Reclassified {result.total} papers. {result.changed} changed bucket.")
        if result.changes:
            click.echo("\nChanges:")
            for cid, old, new in result.changes:
                click.echo(f"  {cid}: {old} -> {new}")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)
        sys.exit(1)
    finally:
        db.close()


cli.add_command(reclassify_cmd, "reclassify")


# --- Pairwise comparison ---


@cli.command()
@click.option("--count", type=int, default=10, help="Number of pairs to compare.")
def compare(count: int) -> None:
    """Interactive pairwise comparison of papers for relevance feedback."""
    from paper_tracker.compare import run_comparison_session

    db = get_db()
    try:
        run_comparison_session(db, count)
    finally:
        db.close()


if __name__ == "__main__":
    cli()
