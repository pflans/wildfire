"""Copy the SQLite database to a timestamped backup file and prune old backups.

    python scripts/backup_db.py --db /var/lib/wildfire/wildfire.db \
        --dest /var/lib/wildfire/backups --keep 14

Uses SQLite's online backup API, so it is safe while the web app and worker are running.
Writes `wildfire-<UTC timestamp>.db` in --dest and keeps only the newest --keep backups.
Does nothing (exit 0) if the database does not exist yet, e.g. on the first deploy.
"""
import argparse
import glob
import os
import sqlite3
import sys
from datetime import datetime, timezone

PREFIX = "wildfire-"
SUFFIX = ".db"


def backup(db_path, dest_dir, keep, now=None):
    """Back up db_path into dest_dir. Returns the new file's path, or None if there is no DB."""
    if not os.path.exists(db_path):
        return None
    os.makedirs(dest_dir, exist_ok=True)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    target = os.path.join(dest_dir, f"{PREFIX}{stamp}{SUFFIX}")
    partial = target + ".partial"
    src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    dst = sqlite3.connect(partial)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    os.replace(partial, target)
    prune(dest_dir, keep)
    return target


def prune(dest_dir, keep):
    """Delete all but the newest `keep` (>= 1) backups. Names sort by timestamp."""
    backups = sorted(glob.glob(os.path.join(dest_dir, f"{PREFIX}*{SUFFIX}")))
    for path in backups[:-keep]:
        os.remove(path)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--db", required=True, help="path of the SQLite database")
    parser.add_argument("--dest", required=True, help="directory for backup files")
    parser.add_argument("--keep", type=int, default=14, help="backups to keep (default 14)")
    args = parser.parse_args(argv)
    if args.keep < 1:
        parser.error("--keep must be at least 1")
    target = backup(args.db, args.dest, args.keep)
    print(f"backed up {args.db} to {target}" if target else f"no database at {args.db}; skipped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
