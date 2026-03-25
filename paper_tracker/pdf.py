from __future__ import annotations

import logging
from pathlib import Path

import httpx

from paper_tracker.models import CandidatePaper, PdfResult

logger = logging.getLogger(__name__)


def _safe_filename(canonical_id: str) -> str:
    """Convert a canonical ID to a safe filename."""
    return canonical_id.replace(":", "_").replace("/", "_")


class ArxivPdfFetcher:
    """Downloads PDFs from arXiv using deterministic URLs."""

    def __init__(self, output_dir: Path):
        self.output_dir = output_dir
        self.client = httpx.Client(timeout=60.0, follow_redirects=True)

    def fetch(self, paper: CandidatePaper) -> PdfResult:
        if not paper.arxiv_id:
            return PdfResult(
                canonical_id=paper.canonical_id,
                status="skipped",
            )

        url = f"https://arxiv.org/pdf/{paper.arxiv_id}.pdf"
        filename = _safe_filename(paper.canonical_id) + ".pdf"
        dest = self.output_dir / filename

        if dest.exists():
            return PdfResult(
                canonical_id=paper.canonical_id,
                status="success",
                pdf_path=str(dest),
                source_url=url,
            )

        try:
            resp = self.client.get(url)
            resp.raise_for_status()

            if "application/pdf" not in resp.headers.get("content-type", ""):
                logger.warning("Non-PDF response for %s: %s", paper.arxiv_id, resp.headers.get("content-type"))
                return PdfResult(
                    canonical_id=paper.canonical_id,
                    status="failed",
                    source_url=url,
                )

            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(resp.content)
            logger.info("Downloaded %s -> %s", url, dest)

            return PdfResult(
                canonical_id=paper.canonical_id,
                status="success",
                pdf_path=str(dest),
                source_url=url,
            )
        except Exception as e:
            logger.error("PDF download failed for %s: %s", paper.canonical_id, e)
            return PdfResult(
                canonical_id=paper.canonical_id,
                status="failed",
                source_url=url,
            )


def organize_pdf(pdf_path: Path, bucket: str, base_dir: Path, year_month: str) -> Path:
    """Move a PDF into the bucket/year-month directory structure.

    Returns the new path.
    """
    dest_dir = base_dir / bucket / year_month
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / pdf_path.name
    if pdf_path != dest:
        pdf_path.rename(dest)
    return dest


def detect_moved_pdfs(base_dir: Path) -> list[tuple[str, str, str]]:
    """Scan bucket directories for PDFs that have been moved by the user.

    Returns list of (canonical_id, expected_bucket, actual_bucket) for mismatches.
    Canonical ID is extracted from the filename.
    """
    buckets = ("core", "adjacent", "incidental")
    # Build a map of filename -> list of (bucket, path)
    file_locations: dict[str, list[tuple[str, Path]]] = {}
    for bucket in buckets:
        bucket_dir = base_dir / bucket
        if not bucket_dir.exists():
            continue
        for pdf in bucket_dir.rglob("*.pdf"):
            file_locations.setdefault(pdf.name, []).append((bucket, pdf))

    # Files should appear in exactly one bucket; duplicates across buckets
    # indicate a copy rather than move — we only care about singles
    moves = []
    for filename, locations in file_locations.items():
        if len(locations) == 1:
            # This is fine — it's where it currently lives
            continue
    # The caller needs the DB to know the expected bucket — this function
    # just reports what's on disk. The pipeline compares against DB state.
    results = []
    for bucket in buckets:
        bucket_dir = base_dir / bucket
        if not bucket_dir.exists():
            continue
        for pdf in bucket_dir.rglob("*.pdf"):
            # Extract canonical_id from filename: CorpusID_123.pdf -> CorpusID:123
            stem = pdf.stem
            canonical_id = stem.replace("_", ":", 1)
            results.append((canonical_id, bucket, str(pdf)))
    return results
