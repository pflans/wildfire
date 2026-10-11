from pathlib import Path


class PdfRenderError(Exception):
    pass


def render_pdf(html_path):
    """Print a local HTML file to PDF bytes with headless Chromium, so the PDF uses
    the same stylesheet as the on-screen report. Backgrounds are kept; the
    template's own @media print rule hides the toolbar."""
    try:
        from playwright.sync_api import sync_playwright

        with sync_playwright() as p:
            browser = p.chromium.launch()
            try:
                page = browser.new_page()
                page.goto(Path(html_path).resolve().as_uri(), wait_until="load")
                return page.pdf(
                    format="Letter",
                    print_background=True,
                    margin={"top": "0.4in", "bottom": "0.4in", "left": "0.4in", "right": "0.4in"},
                )
            finally:
                browser.close()
    except Exception as exc:
        # Playwright errors carry the full browser launch log; the first line is the cause.
        message = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
        raise PdfRenderError(message) from exc
