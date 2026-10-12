import importlib.util
import os
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

SCRIPT = os.path.join(os.path.dirname(__file__), "..", "scripts", "backup_db.py")


@pytest.fixture(scope="module")
def backup_module():
    spec = importlib.util.spec_from_file_location("backup_db", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def make_db(path):
    conn = sqlite3.connect(path)
    conn.execute("CREATE TABLE t (x INTEGER)")
    conn.execute("INSERT INTO t VALUES (42)")
    conn.commit()
    conn.close()


def test_backup_copies_database(backup_module, tmp_path):
    db_path = str(tmp_path / "wildfire.db")
    make_db(db_path)
    now = datetime(2026, 10, 12, 21, 30, 5, tzinfo=timezone.utc)

    target = backup_module.backup(db_path, str(tmp_path / "backups"), keep=3, now=now)

    assert os.path.basename(target) == "wildfire-20261012T213005Z.db"
    assert sqlite3.connect(target).execute("SELECT x FROM t").fetchall() == [(42,)]
    assert os.listdir(tmp_path / "backups") == ["wildfire-20261012T213005Z.db"]


def test_backup_keeps_newest(backup_module, tmp_path):
    db_path = str(tmp_path / "wildfire.db")
    make_db(db_path)
    dest = str(tmp_path / "backups")
    start = datetime(2026, 10, 1, tzinfo=timezone.utc)

    for day in range(5):
        backup_module.backup(db_path, dest, keep=2, now=start + timedelta(days=day))

    assert sorted(os.listdir(dest)) == ["wildfire-20261004T000000Z.db", "wildfire-20261005T000000Z.db"]


def test_backup_skips_missing_database(backup_module, tmp_path, capsys):
    dest = tmp_path / "backups"

    assert backup_module.main(["--db", str(tmp_path / "none.db"), "--dest", str(dest)]) == 0

    assert "skipped" in capsys.readouterr().out
    assert not dest.exists()


def test_keep_must_be_positive(backup_module, tmp_path):
    with pytest.raises(SystemExit):
        backup_module.main(["--db", "x.db", "--dest", str(tmp_path), "--keep", "0"])
