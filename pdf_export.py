"""Print an exported report to PDF with headless Chromium.

The PDF is the same index.html the browser shows, printed with its @page and
@media print rules, so the downloaded PDF matches the on-screen report.
"""
from pathlib import Path

from playwright.sync_api import sync_playwright


def html_file_to_pdf(html_path, pdf_path):
    """Load html_path from disk (so relative images/ and font URLs resolve) and write pdf_path."""
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            page = browser.new_page()
            page.goto(Path(html_path).resolve().as_uri(), wait_until="load")
            # font-display: block hides text until the web fonts load; wait so none are missing.
            page.evaluate("document.fonts.ready.then(() => true)")
            page.pdf(path=str(pdf_path), print_background=True, prefer_css_page_size=True)
        finally:
            browser.close()
