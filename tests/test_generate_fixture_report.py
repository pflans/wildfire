import os
import subprocess
import sys

import pytest

from tests.test_pdf_export import _chromium_available

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@pytest.mark.skipif(not _chromium_available(), reason="headless Chromium not installed")
def test_fixture_report_builds_offline_with_polygons_markers_and_pdf(tmp_path):
    # A subprocess, since the script sets env vars before importing config and patches app.
    result = subprocess.run(
        [sys.executable, os.path.join(ROOT, "scripts", "generate_fixture_report.py"), str(tmp_path)],
        capture_output=True, text=True, timeout=300,
    )

    assert result.returncode == 0, result.stdout + result.stderr
    assert "/generate-report: Report generated\n" in result.stdout
    html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "1234 FIXTURE RIDGE RD" in html
    for label in ("Polygon 1", "Polygon 2", "Marker 3", "Marker 4", "Marker 5"):
        assert label in html
    assert 'src="images/concern_4_2.jpg"' in html
    assert "Fixture Canyon" in html
    assert (tmp_path / "images" / "map.png").exists()
    assert (tmp_path / "report.pdf").read_bytes().startswith(b"%PDF")
