"""Fill a database with deterministic demo reports for developing and screenshotting the UI.

    python scripts/seed_demo_reports.py --db /tmp/demo.db --count 300

No network access and no API keys. Creates 3 projects, one feature and report per property
(versions 1 to 3 spread over the 30 days before 2026-10-10, drafts with none), a status mix of
about 80% ready, 6% failed, 2% queued or generating, 8% draft and 4% archived, failed jobs with
realistic errors, and overrides on a few reports. Refuses to touch an existing database
unless --force is given (which deletes it first).
"""
import argparse
import os
import random
import sqlite3
import sys
from datetime import datetime, timedelta, timezone

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import db  # noqa: E402  (needs ROOT on sys.path)

ANCHOR = datetime(2026, 10, 10, 18, 0, tzinfo=timezone.utc)
PROJECTS = ("Eagle Cove 2026", "Summit Park", "Pinebrook")
STREETS = (
    "Aspen Ridge Rd", "Pine Cone Ln", "Silver Creek Dr", "Ponderosa Way", "Elk Meadow Ct",
    "Juniper Trail", "Lodgepole Ave", "Cinder Cone Rd", "Spruce Hollow Dr", "Granite Pass",
)
ERRORS = (
    "Street View: quota exceeded. 3 of 3 attempts used.",
    "ArcGIS: feature {objectid} not found. 3 of 3 attempts used.",
    "No building footprint found for parcel.",
    "Elevation service timed out after 30 s. 3 of 3 attempts used.",
)
RISKS = ("Low", "Moderate", "High", "Extreme")
ASSESSORS = ("J. Alvarez", "M. Chen", "R. Okafor")
SCORE_FIELDS = ("score_z1", "score_z2", "score_z3", "score_str", "score_acc")


def status_plan(count, rng):
    """Exact status counts for `count` reports, shuffled."""
    shares = (("failed", 0.06), ("queued", 0.01), ("generating", 0.01), ("draft", 0.08),
              ("archived", 0.04))
    counts = {name: max(1, round(count * share)) for name, share in shares}
    counts["ready"] = max(0, count - sum(counts.values()))
    plan = [name for name, n in counts.items() for _ in range(n)][:count]
    plan += ["ready"] * (count - len(plan))
    rng.shuffle(plan)
    return plan


def iso(moment):
    return moment.isoformat(timespec="seconds")


def seed(db_path, count, seed_value):
    rng = random.Random(seed_value)
    db.init_db(db_path)
    project_ids = [db.create_project(db_path, name) for name in PROJECTS]
    plan = status_plan(count, rng)
    failed_jobs, overridable = [], []

    for n, status in enumerate(plan, start=1):
        risk = None if rng.random() < 0.04 else rng.choices(RISKS, weights=(4, 5, 3, 1))[0]
        attrs = {
            "OBJECTID": n,
            "UTAddPtID": f"SUMMIT CO|{rng.randint(10, 9999)} {rng.choice(STREETS)}",
            "ParcelID": f"SM-{rng.randint(100, 999)}-{rng.randint(1000, 9999)}",
            "BuildingID": None if rng.random() < 0.05 else f"B-{n:05d}",
            "risk_rate": risk,
            "assessor": rng.choice(ASSESSORS),
            "assess_date": int((ANCHOR - timedelta(days=rng.randint(40, 120))).timestamp() * 1000),
        }
        base = {"Low": 2, "Moderate": 5, "High": 8, "Extreme": 11}.get(risk, 4)
        for field in SCORE_FIELDS:
            attrs[field] = max(0, base + rng.randint(-2, 3))
        db.upsert_features(
            db_path, "OBJECTID",
            [{"attributes": attrs, "geometry": {"x": -111.1 + rng.random() / 4,
                                                "y": 39.6 + rng.random() / 4}}],
            iso(ANCHOR - timedelta(days=31)),
        )
        report_id = db.create_report(db_path, n, project_id=project_ids[n % len(project_ids)])

        if status != "draft":
            versions = rng.randint(1, 3)
            latest = ANCHOR - timedelta(days=rng.random() * 30)
            ages = sorted((rng.random() * 5 * i for i in range(1, versions)), reverse=True)
            for age in [*ages, 0.0]:
                db.save_report(
                    db_path, n, parcel_acres=round(rng.uniform(0.2, 3.0), 2),
                    building_sqft=float(rng.randint(900, 5200)), map_image_path="images/map.png",
                    streetview_image_path="images/streetview.jpg", streetview_status="OK",
                    generated_at=iso(latest - timedelta(days=age)),
                    in_wui_zone=1, fire_station_distance_mi=round(rng.uniform(0.5, 9), 1),
                    fire_station_name="Station 1",
                )
        if status not in ("ready", "draft"):
            db.set_report_status(db_path, report_id, status)
        if status == "failed":
            failed_jobs.append((report_id, n))
        if status == "ready" and rng.random() < 0.04:
            overridable.append(report_id)

    insert_failed_jobs(db_path, failed_jobs, rng)
    for report_id in overridable:
        db.set_override(db_path, report_id, "risk_rate", rng.choice(("High", "Extreme")))
        if rng.random() < 0.5:
            db.set_override(db_path, report_id, "score_z1", rng.randint(6, 14))
    return plan


def insert_failed_jobs(db_path, failed, rng):
    # No public helper writes a failed job without a running worker, so insert it directly.
    conn = sqlite3.connect(db_path)
    try:
        for report_id, objectid in failed:
            finished = ANCHOR - timedelta(hours=rng.randint(1, 72))
            conn.execute(
                "INSERT INTO jobs (type, report_id, status, attempts, max_attempts, error, "
                "created_at, started_at, finished_at) "
                "VALUES ('regenerate_report', ?, 'failed', 3, 3, ?, ?, ?, ?)",
                (report_id, rng.choice(ERRORS).format(objectid=objectid),
                 iso(finished - timedelta(minutes=2)), iso(finished - timedelta(minutes=1)),
                 iso(finished)),
            )
        conn.commit()
    finally:
        conn.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", required=True, help="SQLite file to create")
    parser.add_argument("--count", type=int, default=300, help="number of reports (default 300)")
    parser.add_argument("--seed", type=int, default=15, help="random seed (default 15)")
    parser.add_argument("--force", action="store_true", help="delete an existing database first")
    args = parser.parse_args(argv)
    if args.count < 8:
        parser.error("--count must be at least 8")
    if os.path.exists(args.db):
        if not args.force:
            print(f"{args.db} already exists; use --force to replace it.", file=sys.stderr)
            return 1
        for suffix in ("", "-wal", "-shm"):
            if os.path.exists(args.db + suffix):
                os.remove(args.db + suffix)
    plan = seed(args.db, args.count, args.seed)
    summary = ", ".join(f"{s}: {plan.count(s)}" for s in db.STATUSES)
    print(f"Seeded {len(plan)} reports into {args.db} ({summary}).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
