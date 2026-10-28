"""Write the Eagle Cove summary sheet for the whole live HA layer to one HTML file.

    python scripts/generate_eagle_cove_summary.py [--output export/eagle_cove_summary.html]

A thin wrapper over summary_sheet.layer_summary. In the app, POST /api/v1/projects/{id}/summary
builds the same sheet from a project's report data.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import summary_sheet  # noqa: E402  (needs the repo root on sys.path)


def _print_progress(completed, total, row):
    status = "with thumbnail" if row["thumbnail_data_uri"] else "no thumbnail"
    print(f"[{completed}/{total}] BuildingID {row['building_id']} ({status})")


def generate_summary(output_path="export/eagle_cove_summary.html"):
    html, rows = summary_sheet.layer_summary(progress=_print_progress)
    os.makedirs(os.path.dirname(output_path) or ".", exist_ok=True)
    with open(output_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"\nWrote {len(rows)} rows to {output_path}")


def main():
    parser = argparse.ArgumentParser(description="Write the Eagle Cove summary sheet.")
    parser.add_argument("--output", default="export/eagle_cove_summary.html")
    args = parser.parse_args()
    generate_summary(args.output)


if __name__ == "__main__":
    main()
