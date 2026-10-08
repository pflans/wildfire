"""Compare two sets of report page PNGs (from generate_fixture_report.py --pages) and
report how much each page changed.

Writes a diff image per changed page into OUTPUT_DIR (unchanged pixels faded, changed
pixels in red), a contact sheet of all the after pages (OUTPUT_DIR/contact.png), and
prints a Markdown table with the percent of pixels changed per page. Without a before
directory (the base branch has no fixture yet) only the contact sheet is written.

    python scripts/compare_report_pages.py head/pages diff/ --before base/pages
"""
import argparse
import glob
import os

from PIL import Image, ImageChops

# Per-channel difference treated as unchanged, so antialiasing noise doesn't count.
PIXEL_TOLERANCE = 16


def _pages(pages_dir):
    return sorted(os.path.basename(path) for path in glob.glob(os.path.join(pages_dir, "page-*.png")))


def _changed_mask(before, after):
    diff = ImageChops.difference(before.convert("RGB"), after.convert("RGB")).convert("L")
    return diff.point(lambda value: 255 if value > PIXEL_TOLERANCE else 0)


def _diff_image(after, mask):
    faded = Image.blend(after.convert("RGB"), Image.new("RGB", after.size, "white"), 0.75)
    return Image.composite(Image.new("RGB", after.size, (230, 0, 14)), faded, mask)


def compare(before_dir, after_dir, output_dir):
    """Return a list of (page filename, status, percent changed) rows."""
    os.makedirs(output_dir, exist_ok=True)
    before_pages, after_pages = _pages(before_dir), _pages(after_dir)
    rows = []
    for name in sorted(set(before_pages) | set(after_pages)):
        if name not in before_pages:
            rows.append((name, "added", None))
            continue
        if name not in after_pages:
            rows.append((name, "removed", None))
            continue
        before = Image.open(os.path.join(before_dir, name))
        after = Image.open(os.path.join(after_dir, name))
        if before.size != after.size:
            rows.append((name, "resized", None))
            continue
        mask = _changed_mask(before, after)
        changed = mask.histogram()[255]
        percent = 100 * changed / (mask.width * mask.height)
        if changed:
            _diff_image(after, mask).save(os.path.join(output_dir, name))
        rows.append((name, "changed" if changed else "unchanged", percent))
    return rows


def contact_sheet(pages_dir, path, columns=4, page_width=400):
    pages = [Image.open(os.path.join(pages_dir, name)).convert("RGB") for name in _pages(pages_dir)]
    if not pages:
        return
    scale = page_width / pages[0].width
    size = (page_width, round(pages[0].height * scale))
    gap = 12
    rows = (len(pages) + columns - 1) // columns
    sheet = Image.new("RGB", (columns * (size[0] + gap) + gap, rows * (size[1] + gap) + gap), (228, 228, 228))
    for index, page in enumerate(pages):
        x = gap + (index % columns) * (size[0] + gap)
        y = gap + (index // columns) * (size[1] + gap)
        sheet.paste(page.resize(size, Image.LANCZOS), (x, y))
    sheet.save(path)


def markdown_table(rows):
    lines = ["| Page | Status | Pixels changed |", "| --- | --- | --- |"]
    for name, status, percent in rows:
        page = int(name.removeprefix("page-").removesuffix(".png"))
        lines.append(f"| {page} | {status} | {'' if percent is None else f'{percent:.2f}%'} |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Compare report page PNGs and print a Markdown summary.")
    parser.add_argument("after_dir")
    parser.add_argument("output_dir")
    parser.add_argument("--before", dest="before_dir", help="Page PNGs to compare against.")
    args = parser.parse_args()
    os.makedirs(args.output_dir, exist_ok=True)
    contact_sheet(args.after_dir, os.path.join(args.output_dir, "contact.png"))
    if args.before_dir:
        print(markdown_table(compare(args.before_dir, args.after_dir, args.output_dir)))


if __name__ == "__main__":
    main()
