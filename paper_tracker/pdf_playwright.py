"""PDF fetcher using Playwright with a pre-authenticated browser session.

Uses an existing browser profile (e.g., Firefox with institutional login cookies)
to download PDFs through institutional proxies. Falls back gracefully if
Playwright is not installed.
"""

from __future__ import annotations

import logging
from pathlib import Path

from paper_tracker.models import CandidatePaper, PdfResult
from paper_tracker.pdf import _safe_filename

logger = logging.getLogger(__name__)


class PlaywrightPdfFetcher:
    """Downloads PDFs using a pre-authenticated browser via Playwright."""

    def __init__(
        self,
        output_dir: Path,
        browser_type: str = "firefox",
        profile_path: str | None = None,
    ):
        self.output_dir = output_dir
        self.browser_type = browser_type
        self.profile_path = profile_path
        self._browser = None
        self._context = None

    def _ensure_browser(self):
        if self._context is not None:
            return

        try:
            from playwright.sync_api import sync_playwright
        except ImportError:
            raise RuntimeError(
                "Playwright is not installed. Install with: pip install playwright && playwright install"
            )

        self._pw = sync_playwright().start()

        if self.browser_type == "firefox":
            launch_kwargs = {}
            if self.profile_path:
                launch_kwargs["firefox_user_prefs"] = {}
            self._browser = self._pw.firefox.launch(headless=True)
        elif self.browser_type == "chromium":
            self._browser = self._pw.chromium.launch(headless=True)
        else:
            self._browser = self._pw.webkit.launch(headless=True)

        context_kwargs = {}
        if self.profile_path:
            storage_state = Path(self.profile_path)
            if storage_state.exists():
                context_kwargs["storage_state"] = str(storage_state)

        self._context = self._browser.new_context(
            accept_downloads=True,
            **context_kwargs,
        )

    def fetch(self, paper: CandidatePaper) -> PdfResult:
        # Build candidate URLs to try
        urls = []
        if paper.doi:
            urls.append(f"https://doi.org/{paper.doi}")
        if paper.arxiv_id:
            urls.append(f"https://arxiv.org/pdf/{paper.arxiv_id}.pdf")

        if not urls:
            return PdfResult(canonical_id=paper.canonical_id, status="skipped")

        filename = _safe_filename(paper.canonical_id) + ".pdf"
        dest = self.output_dir / filename
        if dest.exists():
            return PdfResult(
                canonical_id=paper.canonical_id,
                status="success",
                pdf_path=str(dest),
                source_url=urls[0],
            )

        try:
            self._ensure_browser()
        except RuntimeError as e:
            logger.error("Playwright not available: %s", e)
            return PdfResult(canonical_id=paper.canonical_id, status="failed")

        page = self._context.new_page()
        try:
            for url in urls:
                try:
                    resp = page.goto(url, wait_until="load", timeout=30000)
                    if resp and "application/pdf" in (resp.headers.get("content-type", "")):
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        # Download the PDF content
                        content = page.content()
                        # For actual PDF responses, use the response body
                        pdf_bytes = resp.body()
                        dest.write_bytes(pdf_bytes)
                        logger.info("Downloaded via Playwright %s -> %s", url, dest)
                        return PdfResult(
                            canonical_id=paper.canonical_id,
                            status="success",
                            pdf_path=str(dest),
                            source_url=url,
                        )
                except Exception as e:
                    logger.warning("Playwright fetch failed for %s: %s", url, e)
                    continue
        finally:
            page.close()

        return PdfResult(canonical_id=paper.canonical_id, status="failed", source_url=urls[0])

    def close(self):
        if self._context:
            self._context.close()
        if self._browser:
            self._browser.close()
        if hasattr(self, "_pw"):
            self._pw.stop()


class ChainedPdfFetcher:
    """Tries multiple PDF fetchers in order until one succeeds."""

    def __init__(self, fetchers: list):
        self.fetchers = fetchers

    def fetch(self, paper: CandidatePaper) -> PdfResult:
        for fetcher in self.fetchers:
            result = fetcher.fetch(paper)
            if result.status == "success":
                return result
        # Return the last result (or skipped if no fetchers)
        if self.fetchers:
            return result
        return PdfResult(canonical_id=paper.canonical_id, status="skipped")
