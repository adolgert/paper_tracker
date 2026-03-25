from pathlib import Path

from paper_tracker.models import CandidatePaper
from paper_tracker.pdf import _safe_filename, detect_moved_pdfs, organize_pdf


def test_safe_filename():
    assert _safe_filename("CorpusID:123") == "CorpusID_123"
    assert _safe_filename("DOI:10.1234/test") == "DOI_10.1234_test"


def test_organize_pdf(tmp_path):
    # Create a fake PDF
    src = tmp_path / "CorpusID_123.pdf"
    src.write_bytes(b"%PDF-fake")

    new_path = organize_pdf(src, "core", tmp_path, "2025/03")

    assert new_path == tmp_path / "core" / "2025/03" / "CorpusID_123.pdf"
    assert new_path.exists()
    assert not src.exists()  # moved, not copied


def test_detect_moved_pdfs(tmp_path):
    # Set up bucket directories with PDFs
    core_dir = tmp_path / "core" / "2025" / "03"
    core_dir.mkdir(parents=True)
    (core_dir / "CorpusID_123.pdf").write_bytes(b"%PDF")

    adjacent_dir = tmp_path / "adjacent" / "2025" / "03"
    adjacent_dir.mkdir(parents=True)
    (adjacent_dir / "CorpusID_456.pdf").write_bytes(b"%PDF")

    results = detect_moved_pdfs(tmp_path)
    assert len(results) == 2

    by_id = {r[0]: r for r in results}
    assert "CorpusID:123" in by_id
    assert by_id["CorpusID:123"][1] == "core"
    assert "CorpusID:456" in by_id
    assert by_id["CorpusID:456"][1] == "adjacent"
