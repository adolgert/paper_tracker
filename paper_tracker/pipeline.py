from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from paper_tracker.db import Database
from paper_tracker.models import (
    CandidatePaper,
    Classification,
    Classifier,
    PaperSource,
    PdfFetcher,
    PdfResult,
)
from paper_tracker.pdf import detect_moved_pdfs, organize_pdf

logger = logging.getLogger(__name__)


@dataclass
class SweepResult:
    total_candidates: int = 0
    already_seen: int = 0
    new_papers: list[CandidatePaper] = field(default_factory=list)
    classifications: dict[str, Classification] = field(default_factory=dict)
    downloads: dict[str, PdfResult] = field(default_factory=dict)
    feedback_corrections: list[tuple[str, str, str]] = field(default_factory=list)


def sweep(
    db: Database,
    source: PaperSource,
    since: datetime | None = None,
    classifier: Classifier | None = None,
    pdf_fetcher: PdfFetcher | None = None,
    pdf_base_dir: Path | None = None,
    extra_sources: list[PaperSource] | None = None,
) -> SweepResult:
    """Run a sweep: fetch candidates, deduplicate, classify, download PDFs."""
    seeds = db.list_seeds()
    if not seeds:
        return SweepResult()

    candidates = source.fetch(seeds, since=since)

    # Merge candidates from additional sources
    if extra_sources:
        for extra in extra_sources:
            extra_candidates = extra.fetch(seeds, since=since)
            candidates.extend(extra_candidates)

    result = SweepResult(total_candidates=len(candidates))

    unseen = db.filter_unseen(candidates)
    result.already_seen = result.total_candidates - len(unseen)
    result.new_papers = unseen

    for paper in unseen:
        db.mark_seen(paper)

        # Classify
        if classifier:
            cls = classifier.classify(paper, seeds)
            db.save_classification(cls)
            result.classifications[paper.canonical_id] = cls

        # Download PDF
        if pdf_fetcher:
            pdf_result = pdf_fetcher.fetch(paper)
            db.save_download(pdf_result)
            result.downloads[paper.canonical_id] = pdf_result

            # Organize into bucket directory
            if (
                pdf_base_dir
                and pdf_result.status == "success"
                and pdf_result.pdf_path
                and paper.canonical_id in result.classifications
            ):
                bucket = result.classifications[paper.canonical_id].bucket
                now = datetime.now()
                year_month = f"{now.year}/{now.month:02d}"
                new_path = organize_pdf(
                    Path(pdf_result.pdf_path), bucket, pdf_base_dir, year_month
                )
                pdf_result.pdf_path = str(new_path)
                db.update_pdf_path(paper.canonical_id, str(new_path))

    # Check for file-system feedback (PDFs moved between buckets)
    if pdf_base_dir and pdf_base_dir.exists():
        result.feedback_corrections = _check_feedback(db, pdf_base_dir)

    return result


def _check_feedback(
    db: Database, base_dir: Path
) -> list[tuple[str, str, str]]:
    """Detect PDFs moved between bucket directories and record corrections."""
    corrections = []
    for canonical_id, actual_bucket, pdf_path in detect_moved_pdfs(base_dir):
        cls = db.get_classification(canonical_id)
        if cls and cls.bucket != actual_bucket:
            logger.info(
                "Feedback: %s moved from %s to %s", canonical_id, cls.bucket, actual_bucket
            )
            db.save_feedback(canonical_id, f"reclassified:{cls.bucket}->{actual_bucket}")
            corrections.append((canonical_id, cls.bucket, actual_bucket))
    return corrections


@dataclass
class ReclassifyResult:
    total: int = 0
    changed: int = 0
    changes: list[tuple[str, str, str]] = field(default_factory=list)  # (id, old_bucket, new_bucket)


def reclassify(
    db: Database,
    classifier: Classifier,
    since: datetime | None = None,
    bucket: str | None = None,
) -> ReclassifyResult:
    """Re-run classification on previously seen papers."""
    papers = db.list_seen_papers(since=since, bucket=bucket)
    seeds = db.list_seeds()
    result = ReclassifyResult(total=len(papers))

    for paper in papers:
        old_cls = db.get_classification(paper.canonical_id)
        new_cls = classifier.classify(paper, seeds)
        db.save_classification(new_cls)

        if old_cls and old_cls.bucket != new_cls.bucket:
            result.changed += 1
            result.changes.append((paper.canonical_id, old_cls.bucket, new_cls.bucket))

    return result


def format_report(result: SweepResult) -> str:
    """Format sweep results as a Markdown report."""
    lines: list[str] = []
    lines.append("# Paper Tracker Sweep Report")
    lines.append("")
    lines.append(f"**Total candidates found:** {result.total_candidates}")
    lines.append(f"**Already seen:** {result.already_seen}")
    lines.append(f"**New papers:** {len(result.new_papers)}")

    if result.classifications:
        buckets = defaultdict(int)
        for cls in result.classifications.values():
            buckets[cls.bucket] += 1
        lines.append("")
        lines.append("**Classification breakdown:**")
        for bucket in ("core", "adjacent", "incidental"):
            if buckets[bucket]:
                lines.append(f"- {bucket}: {buckets[bucket]}")

    if result.downloads:
        success = sum(1 for d in result.downloads.values() if d.status == "success")
        failed = sum(1 for d in result.downloads.values() if d.status == "failed")
        skipped = sum(1 for d in result.downloads.values() if d.status == "skipped")
        lines.append("")
        lines.append(f"**Downloads:** {success} succeeded, {failed} failed, {skipped} skipped (no arXiv ID)")

    lines.append("")

    if not result.new_papers:
        lines.append("No new papers found.")
        return "\n".join(lines)

    # Group by bucket if classifications exist
    if result.classifications:
        for bucket in ("core", "adjacent", "incidental"):
            bucket_papers = [
                p for p in result.new_papers
                if result.classifications.get(p.canonical_id, Classification(
                    canonical_id="", bucket="incidental", confidence="low", rationale=""
                )).bucket == bucket
            ]
            if not bucket_papers:
                continue

            lines.append(f"## {bucket.title()} Papers")
            lines.append("")

            for paper in bucket_papers:
                cls = result.classifications.get(paper.canonical_id)
                dl = result.downloads.get(paper.canonical_id)
                _format_paper(lines, paper, cls, dl, condensed=(bucket == "incidental"))

    else:
        # Phase 1 fallback: no classification
        lines.append("## New Papers")
        lines.append("")
        for paper in result.new_papers:
            _format_paper(lines, paper)

    if result.feedback_corrections:
        lines.append("## User Feedback Detected")
        lines.append("")
        for cid, old_bucket, new_bucket in result.feedback_corrections:
            lines.append(f"- {cid}: {old_bucket} -> {new_bucket}")
        lines.append("")

    return "\n".join(lines)


def _format_paper(
    lines: list[str],
    paper: CandidatePaper,
    cls: Classification | None = None,
    dl: PdfResult | None = None,
    condensed: bool = False,
) -> None:
    authors_str = ", ".join(paper.authors[:3])
    if len(paper.authors) > 3:
        authors_str += " et al."

    if condensed:
        rationale = f" — {cls.rationale}" if cls else ""
        lines.append(f"- **{paper.title}** ({paper.year or '?'}) {authors_str}{rationale}")
        return

    lines.append(f"### {paper.title}")
    lines.append("")
    lines.append(f"- **Authors:** {authors_str}")
    if paper.year:
        lines.append(f"- **Year:** {paper.year}")
    if paper.venue:
        lines.append(f"- **Venue:** {paper.venue}")
    lines.append(f"- **ID:** {paper.canonical_id}")
    if paper.co_citation_count > 1:
        lines.append(f"- **Co-citations:** {paper.co_citation_count} seed papers")
    if cls:
        lines.append(f"- **Relevance:** {cls.bucket} ({cls.confidence})")
        lines.append(f"- **Rationale:** {cls.rationale}")
    if dl:
        if dl.status == "success":
            lines.append(f"- **PDF:** {dl.pdf_path}")
        elif dl.status == "failed":
            lines.append("- **PDF:** download failed")
        else:
            lines.append("- **PDF:** not available (no arXiv ID)")
    if paper.doi:
        lines.append(f"- **DOI:** {paper.doi}")
    if paper.arxiv_id:
        lines.append(f"- **arXiv:** {paper.arxiv_id}")
    if paper.abstract:
        abstract = paper.abstract[:300]
        if len(paper.abstract) > 300:
            abstract += "..."
        lines.append(f"- **Abstract:** {abstract}")
    else:
        lines.append("- **Abstract:** *not available*")
    lines.append("")
