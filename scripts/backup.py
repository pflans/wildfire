"""Back up the SQLite database and STORAGE_DIR into one timestamped .tar.gz.

The database is copied with SQLite's online backup API, so the web app and worker can keep
running. Only the newest --keep archives in the destination are kept.

    python scripts/backup.py /data/wildfire.db /data/storage /backups --keep 14

Restore: stop the containers, then extract an archive into the data volume
(`tar -xzf wildfire-<time>.tar.gz -C /data`).
"""
import argparse
import glob
import os
import sqlite3
import sys
import tarfile
import tempfile
from datetime import datetime, timezone


def backup(db_path, storage_dir, dest_dir, keep=14, now=None):
    """Write dest_dir/wildfire-<UTC time>.tar.gz and prune old ones. Returns the archive path."""
    os.makedirs(dest_dir, exist_ok=True)
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y%m%dT%H%M%SZ")
    archive = os.path.join(dest_dir, f"wildfire-{stamp}.tar.gz")
    with tempfile.TemporaryDirectory() as tmp:
        db_copy = os.path.join(tmp, os.path.basename(db_path))
        source = sqlite3.connect(db_path)
        target = sqlite3.connect(db_copy)
        try:
            source.backup(target)
        finally:
            target.close()
            source.close()
        partial = f"{archive}.tmp"
        with tarfile.open(partial, "w:gz") as tar:
            tar.add(db_copy, arcname=os.path.basename(db_path))
            if os.path.isdir(storage_dir):
                tar.add(storage_dir, arcname=os.path.basename(os.path.normpath(storage_dir)))
        os.replace(partial, archive)

    archives = sorted(glob.glob(os.path.join(dest_dir, "wildfire-*.tar.gz")))
    for old in archives[:-keep] if keep > 0 else []:
        os.remove(old)
    return archive


def main(argv=None):
    parser = argparse.ArgumentParser(description="Back up the database and report files.")
    parser.add_argument("database", help="SQLite database path (DATABASE)")
    parser.add_argument("storage", help="Report files directory (STORAGE_DIR)")
    parser.add_argument("dest", help="Directory to write the archive to")
    parser.add_argument("--keep", type=int, default=14, help="Archives to keep (default 14)")
    args = parser.parse_args(argv)

    if not os.path.exists(args.database):
        print(f"{args.database} does not exist yet; nothing to back up")
        return 0
    print(f"wrote {backup(args.database, args.storage, args.dest, keep=args.keep)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
