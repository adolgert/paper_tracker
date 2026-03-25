from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from paper_tracker.models import (
    CandidatePaper,
    Classification,
    PairwiseComparison,
    PdfResult,
    SeedPaper,
    TrackedAuthor,
)

SCHEMA = """
CREATE TABLE IF NOT EXISTS seed_papers (
    canonical_id TEXT PRIMARY KEY,
    doi TEXT,
    arxiv_id TEXT,
    s2_corpus_id TEXT,
    title TEXT NOT NULL,
    authors TEXT,
    venue TEXT,
    year INTEGER,
    abstract TEXT,
    added_at TIMESTAMP NOT NULL,
    removed_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS tracked_authors (
    s2_author_id TEXT PRIMARY KEY,
    orcid TEXT,
    name TEXT,
    added_at TIMESTAMP NOT NULL
);

CREATE TABLE IF NOT EXISTS seen_papers (
    canonical_id TEXT PRIMARY KEY,
    doi TEXT,
    arxiv_id TEXT,
    s2_corpus_id TEXT,
    title TEXT NOT NULL,
    authors TEXT,
    venue TEXT,
    year INTEGER,
    abstract TEXT,
    first_seen_at TIMESTAMP NOT NULL,
    source TEXT,
    seed_citations TEXT,
    co_citation_count INTEGER
);

CREATE TABLE IF NOT EXISTS classifications (
    canonical_id TEXT PRIMARY KEY REFERENCES seen_papers,
    bucket TEXT,
    confidence TEXT,
    rationale TEXT,
    prompt_version TEXT,
    model TEXT,
    classified_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS downloads (
    canonical_id TEXT PRIMARY KEY REFERENCES seen_papers,
    pdf_path TEXT,
    source_url TEXT,
    status TEXT,
    attempted_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS user_feedback (
    canonical_id TEXT PRIMARY KEY REFERENCES seen_papers,
    action TEXT,
    acted_at TIMESTAMP
);

CREATE TABLE IF NOT EXISTS pairwise_comparisons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_a_id TEXT REFERENCES seen_papers,
    paper_b_id TEXT REFERENCES seen_papers,
    winner TEXT,
    compared_at TIMESTAMP
);
"""


class Database:
    def __init__(self, db_path: str = "paper_tracker.db"):
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self._init_schema()

    def _init_schema(self) -> None:
        self.conn.executescript(SCHEMA)

    def close(self) -> None:
        self.conn.close()

    # --- Seed papers ---

    def add_seed(self, paper: SeedPaper) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT OR REPLACE INTO seed_papers
               (canonical_id, doi, arxiv_id, s2_corpus_id, title, authors,
                venue, year, abstract, added_at, removed_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL)""",
            (
                paper.canonical_id,
                paper.doi,
                paper.arxiv_id,
                paper.s2_corpus_id,
                paper.title,
                paper.authors_json,
                paper.venue,
                paper.year,
                paper.abstract,
                paper.added_at.isoformat() if paper.added_at else now,
            ),
        )
        self.conn.commit()

    def remove_seed(self, canonical_id: str) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        cur = self.conn.execute(
            "UPDATE seed_papers SET removed_at = ? WHERE canonical_id = ? AND removed_at IS NULL",
            (now, canonical_id),
        )
        self.conn.commit()
        return cur.rowcount > 0

    def list_seeds(self) -> list[SeedPaper]:
        rows = self.conn.execute(
            "SELECT * FROM seed_papers WHERE removed_at IS NULL ORDER BY added_at"
        ).fetchall()
        return [self._row_to_seed(r) for r in rows]

    def get_seed(self, canonical_id: str) -> SeedPaper | None:
        row = self.conn.execute(
            "SELECT * FROM seed_papers WHERE canonical_id = ? AND removed_at IS NULL",
            (canonical_id,),
        ).fetchone()
        return self._row_to_seed(row) if row else None

    def _row_to_seed(self, row: sqlite3.Row) -> SeedPaper:
        return SeedPaper(
            canonical_id=row["canonical_id"],
            doi=row["doi"],
            arxiv_id=row["arxiv_id"],
            s2_corpus_id=row["s2_corpus_id"],
            title=row["title"],
            authors=json.loads(row["authors"]) if row["authors"] else [],
            venue=row["venue"],
            year=row["year"],
            abstract=row["abstract"],
            added_at=datetime.fromisoformat(row["added_at"]) if row["added_at"] else None,
        )

    # --- Seen papers / deduplication ---

    def is_seen(self, canonical_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM seen_papers WHERE canonical_id = ?", (canonical_id,)
        ).fetchone()
        return row is not None

    def is_seed(self, canonical_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM seed_papers WHERE canonical_id = ? AND removed_at IS NULL",
            (canonical_id,),
        ).fetchone()
        return row is not None

    def filter_unseen(self, candidates: list[CandidatePaper]) -> list[CandidatePaper]:
        return [c for c in candidates if not self.is_seen(c.canonical_id) and not self.is_seed(c.canonical_id)]

    def mark_seen(self, paper: CandidatePaper) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT OR IGNORE INTO seen_papers
               (canonical_id, doi, arxiv_id, s2_corpus_id, title, authors,
                venue, year, abstract, first_seen_at, source,
                seed_citations, co_citation_count)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                paper.canonical_id,
                paper.doi,
                paper.arxiv_id,
                paper.s2_corpus_id,
                paper.title,
                paper.authors_json,
                paper.venue,
                paper.year,
                paper.abstract,
                now,
                paper.source,
                paper.seed_citations_json,
                paper.co_citation_count,
            ),
        )
        self.conn.commit()

    # --- Classifications ---

    def save_classification(self, cls: Classification) -> None:
        self.conn.execute(
            """INSERT OR REPLACE INTO classifications
               (canonical_id, bucket, confidence, rationale, prompt_version, model, classified_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (
                cls.canonical_id,
                cls.bucket,
                cls.confidence,
                cls.rationale,
                cls.prompt_version,
                cls.model,
                cls.classified_at.isoformat() if cls.classified_at else datetime.now(timezone.utc).isoformat(),
            ),
        )
        self.conn.commit()

    def get_classification(self, canonical_id: str) -> Classification | None:
        row = self.conn.execute(
            "SELECT * FROM classifications WHERE canonical_id = ?", (canonical_id,)
        ).fetchone()
        if not row:
            return None
        return Classification(
            canonical_id=row["canonical_id"],
            bucket=row["bucket"],
            confidence=row["confidence"],
            rationale=row["rationale"],
            prompt_version=row["prompt_version"],
            model=row["model"],
            classified_at=datetime.fromisoformat(row["classified_at"]) if row["classified_at"] else None,
        )

    def list_classifications(
        self, bucket: str | None = None, since: datetime | None = None
    ) -> list[tuple[CandidatePaper, Classification]]:
        query = """
            SELECT s.*, c.bucket, c.confidence, c.rationale, c.prompt_version, c.model, c.classified_at
            FROM seen_papers s JOIN classifications c ON s.canonical_id = c.canonical_id
            WHERE 1=1
        """
        params: list = []
        if bucket:
            query += " AND c.bucket = ?"
            params.append(bucket)
        if since:
            query += " AND c.classified_at >= ?"
            params.append(since.isoformat())
        query += " ORDER BY c.classified_at DESC"

        rows = self.conn.execute(query, params).fetchall()
        results = []
        for r in rows:
            paper = CandidatePaper(
                canonical_id=r["canonical_id"],
                doi=r["doi"],
                arxiv_id=r["arxiv_id"],
                s2_corpus_id=r["s2_corpus_id"],
                title=r["title"],
                authors=json.loads(r["authors"]) if r["authors"] else [],
                venue=r["venue"],
                year=r["year"],
                abstract=r["abstract"],
                source=r["source"] or "",
                seed_citations=json.loads(r["seed_citations"]) if r["seed_citations"] else [],
                co_citation_count=r["co_citation_count"] or 0,
            )
            cls = Classification(
                canonical_id=r["canonical_id"],
                bucket=r["bucket"],
                confidence=r["confidence"],
                rationale=r["rationale"],
                prompt_version=r["prompt_version"],
                model=r["model"],
                classified_at=datetime.fromisoformat(r["classified_at"]) if r["classified_at"] else None,
            )
            results.append((paper, cls))
        return results

    # --- Downloads ---

    def save_download(self, result: PdfResult) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT OR REPLACE INTO downloads
               (canonical_id, pdf_path, source_url, status, attempted_at)
               VALUES (?, ?, ?, ?, ?)""",
            (result.canonical_id, result.pdf_path, result.source_url, result.status, now),
        )
        self.conn.commit()

    def get_download(self, canonical_id: str) -> PdfResult | None:
        row = self.conn.execute(
            "SELECT * FROM downloads WHERE canonical_id = ?", (canonical_id,)
        ).fetchone()
        if not row:
            return None
        return PdfResult(
            canonical_id=row["canonical_id"],
            status=row["status"],
            pdf_path=row["pdf_path"],
            source_url=row["source_url"],
        )

    def update_pdf_path(self, canonical_id: str, new_path: str) -> None:
        self.conn.execute(
            "UPDATE downloads SET pdf_path = ? WHERE canonical_id = ?",
            (new_path, canonical_id),
        )
        self.conn.commit()

    # --- User feedback ---

    def save_feedback(self, canonical_id: str, action: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT OR REPLACE INTO user_feedback
               (canonical_id, action, acted_at)
               VALUES (?, ?, ?)""",
            (canonical_id, action, now),
        )
        self.conn.commit()

    def get_feedback(self, canonical_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT action FROM user_feedback WHERE canonical_id = ?", (canonical_id,)
        ).fetchone()
        return row["action"] if row else None

    # --- Tracked authors ---

    def add_author(self, author: TrackedAuthor) -> None:
        now = datetime.now(timezone.utc).isoformat()
        self.conn.execute(
            """INSERT OR REPLACE INTO tracked_authors
               (s2_author_id, orcid, name, added_at)
               VALUES (?, ?, ?, ?)""",
            (author.s2_author_id, author.orcid, author.name, author.added_at or now),
        )
        self.conn.commit()

    def remove_author(self, s2_author_id: str) -> bool:
        cur = self.conn.execute(
            "DELETE FROM tracked_authors WHERE s2_author_id = ?", (s2_author_id,)
        )
        self.conn.commit()
        return cur.rowcount > 0

    def list_authors(self) -> list[TrackedAuthor]:
        rows = self.conn.execute(
            "SELECT * FROM tracked_authors ORDER BY added_at"
        ).fetchall()
        return [
            TrackedAuthor(
                s2_author_id=r["s2_author_id"],
                name=r["name"],
                orcid=r["orcid"],
                added_at=datetime.fromisoformat(r["added_at"]) if r["added_at"] else None,
            )
            for r in rows
        ]

    # --- Pairwise comparisons ---

    def save_comparison(self, comp: PairwiseComparison) -> int:
        now = datetime.now(timezone.utc).isoformat()
        cur = self.conn.execute(
            """INSERT INTO pairwise_comparisons
               (paper_a_id, paper_b_id, winner, compared_at)
               VALUES (?, ?, ?, ?)""",
            (comp.paper_a_id, comp.paper_b_id, comp.winner, comp.compared_at or now),
        )
        self.conn.commit()
        return cur.lastrowid

    def list_comparisons(self) -> list[PairwiseComparison]:
        rows = self.conn.execute(
            "SELECT * FROM pairwise_comparisons ORDER BY compared_at DESC"
        ).fetchall()
        return [
            PairwiseComparison(
                id=r["id"],
                paper_a_id=r["paper_a_id"],
                paper_b_id=r["paper_b_id"],
                winner=r["winner"],
                compared_at=datetime.fromisoformat(r["compared_at"]) if r["compared_at"] else None,
            )
            for r in rows
        ]

    def count_comparisons(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) as n FROM pairwise_comparisons").fetchone()
        return row["n"]

    # --- Stats queries ---

    def candidates_per_seed(self) -> list[tuple[str, str, int]]:
        """Return (seed_canonical_id, title, count) for citation sources."""
        rows = self.conn.execute("""
            SELECT sp.canonical_id, sp.title, COUNT(seen.canonical_id) as cnt
            FROM seed_papers sp
            LEFT JOIN seen_papers seen ON seen.seed_citations LIKE '%' || sp.canonical_id || '%'
            WHERE sp.removed_at IS NULL
            GROUP BY sp.canonical_id
            ORDER BY cnt DESC
        """).fetchall()
        return [(r["canonical_id"], r["title"], r["cnt"]) for r in rows]

    def classification_stats(self) -> dict[str, int]:
        """Return counts per bucket."""
        rows = self.conn.execute(
            "SELECT bucket, COUNT(*) as cnt FROM classifications GROUP BY bucket"
        ).fetchall()
        return {r["bucket"]: r["cnt"] for r in rows}

    def noise_stats(self) -> list[tuple[str, str, int, int, float]]:
        """Per-seed: (id, title, total_candidates, core_count, core_rate)."""
        rows = self.conn.execute("""
            SELECT
                sp.canonical_id,
                sp.title,
                COUNT(seen.canonical_id) as total,
                SUM(CASE WHEN c.bucket = 'core' THEN 1 ELSE 0 END) as core_count
            FROM seed_papers sp
            LEFT JOIN seen_papers seen ON seen.seed_citations LIKE '%' || sp.canonical_id || '%'
            LEFT JOIN classifications c ON seen.canonical_id = c.canonical_id
            WHERE sp.removed_at IS NULL
            GROUP BY sp.canonical_id
            ORDER BY total DESC
        """).fetchall()
        results = []
        for r in rows:
            total = r["total"]
            core = r["core_count"] or 0
            rate = core / total if total > 0 else 0.0
            results.append((r["canonical_id"], r["title"], total, core, rate))
        return results

    def total_seen(self) -> int:
        row = self.conn.execute("SELECT COUNT(*) as n FROM seen_papers").fetchone()
        return row["n"]

    # --- Reclassify support ---

    def list_seen_papers(
        self, since: datetime | None = None, bucket: str | None = None,
    ) -> list[CandidatePaper]:
        """Return seen papers, optionally filtered."""
        query = "SELECT s.* FROM seen_papers s"
        conditions = []
        params: list = []

        if bucket:
            query += " JOIN classifications c ON s.canonical_id = c.canonical_id"
            conditions.append("c.bucket = ?")
            params.append(bucket)
        if since:
            conditions.append("s.first_seen_at >= ?")
            params.append(since.isoformat())

        if conditions:
            query += " WHERE " + " AND ".join(conditions)
        query += " ORDER BY s.first_seen_at DESC"

        rows = self.conn.execute(query, params).fetchall()
        return [
            CandidatePaper(
                canonical_id=r["canonical_id"],
                doi=r["doi"],
                arxiv_id=r["arxiv_id"],
                s2_corpus_id=r["s2_corpus_id"],
                title=r["title"],
                authors=json.loads(r["authors"]) if r["authors"] else [],
                venue=r["venue"],
                year=r["year"],
                abstract=r["abstract"],
                source=r["source"] or "",
                seed_citations=json.loads(r["seed_citations"]) if r["seed_citations"] else [],
                co_citation_count=r["co_citation_count"] or 0,
            )
            for r in rows
        ]
