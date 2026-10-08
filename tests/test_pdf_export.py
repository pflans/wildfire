import re

import pytest

import pdf_export


def _chromium_available():
    try:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            p.chromium.launch().close()
        return True
    except Exception:
        return False


@pytest.mark.skipif(not _chromium_available(), reason="headless Chromium not installed")
def test_html_file_to_pdf_prints_letter_pages_with_print_css(tmp_path):
    # Fixed-height blocks rather than text, so the page count doesn't depend on installed fonts.
    html_path = tmp_path / "index.html"
    html_path.write_text(
        "<!doctype html><style>@page { size: letter; } @media print { .toolbar { display: none; } }"
        ".page { height: 1in; break-before: page; } .page:first-of-type { break-before: auto; }</style>"
        "<div class='toolbar' style='height: 20in'></div>"
        "<section class='page'></section><section class='page'></section>",
        encoding="utf-8",
    )
    pdf_path = tmp_path / "report.pdf"

    pdf_export.html_file_to_pdf(html_path, pdf_path)

    data = pdf_path.read_bytes()
    assert data.startswith(b"%PDF")
    assert re.findall(rb"/Count (\d+)", data) == [b"2"]
    assert b"/MediaBox [0 0 612 792]" in data
