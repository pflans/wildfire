from PIL import Image

from scripts import compare_report_pages


def _page(pages_dir, number, color="white", mark=None):
    pages_dir.mkdir(exist_ok=True)
    image = Image.new("RGB", (100, 100), color)
    if mark:
        for x in range(mark):
            for y in range(10):
                image.putpixel((x, y), (0, 0, 0))
    image.save(pages_dir / f"page-{number:02}.png")


def test_compare_reports_changed_unchanged_added_and_removed_pages(tmp_path):
    before, after, out = tmp_path / "before", tmp_path / "after", tmp_path / "diff"
    _page(before, 1)
    _page(after, 1)
    _page(before, 2)
    _page(after, 2, mark=10)
    _page(before, 3)
    _page(after, 4)

    rows = compare_report_pages.compare(str(before), str(after), str(out))

    assert rows == [
        ("page-01.png", "unchanged", 0.0),
        ("page-02.png", "changed", 1.0),
        ("page-03.png", "removed", None),
        ("page-04.png", "added", None),
    ]
    assert sorted(p.name for p in out.iterdir()) == ["page-02.png"]


def test_compare_ignores_differences_within_tolerance(tmp_path):
    before, after, out = tmp_path / "before", tmp_path / "after", tmp_path / "diff"
    _page(before, 1, color=(200, 200, 200))
    _page(after, 1, color=(210, 200, 200))

    assert compare_report_pages.compare(str(before), str(after), str(out)) == [("page-01.png", "unchanged", 0.0)]


def test_markdown_table_lists_page_numbers_and_percentages():
    table = compare_report_pages.markdown_table([
        ("page-01.png", "unchanged", 0.0),
        ("page-12.png", "changed", 2.345),
        ("page-13.png", "added", None),
    ])

    assert table.splitlines()[2:] == [
        "| 1 | unchanged | 0.00% |",
        "| 12 | changed | 2.35% |",
        "| 13 | added |  |",
    ]


def test_contact_sheet_tiles_every_page(tmp_path):
    pages = tmp_path / "pages"
    for number in range(1, 6):
        _page(pages, number)

    compare_report_pages.contact_sheet(str(pages), str(tmp_path / "contact.png"), columns=4, page_width=50)

    sheet = Image.open(tmp_path / "contact.png")
    assert sheet.size == (4 * 62 + 12, 2 * 62 + 12)
