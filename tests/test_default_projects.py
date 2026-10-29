"""The Eagle Mountain and Deer Crest projects the app creates at startup."""
import app as app_module
import db
from projects_support import HA_LAYER_URL
from jobs_support import sql

DC_URL = "https://example.test/dc/FeatureServer/43"
DEFAULTS = [("Eagle Mountain", db.EAGLE_COVE_SOURCE), ("Deer Crest", DC_URL)]


def make_app(tmp_path, defaults=DEFAULTS):
    return app_module.create_app({
        "DATABASE": str(tmp_path / "reports.db"), "STORAGE_DIR": str(tmp_path),
        "TESTING": True, "DEFAULT_PROJECTS": defaults})


def test_startup_creates_default_projects_with_sync_jobs(tmp_path):
    path = make_app(tmp_path).config["DATABASE"]
    projects = {b["name"]: b for b in db.list_projects_page(path)[0]}
    assert set(projects) == {"Eagle Mountain", "Deer Crest"}
    assert projects["Eagle Mountain"]["source_url"] == HA_LAYER_URL
    assert projects["Deer Crest"]["source_url"] == DC_URL
    assert all(b["profile"] == "eagle_cove" for b in projects.values())
    jobs = sql(path, "SELECT project_id, type FROM jobs ORDER BY project_id")
    assert [tuple(j) for j in jobs] == [(projects["Eagle Mountain"]["id"], "sync_project_source"),
                                       (projects["Deer Crest"]["id"], "sync_project_source")]


def test_restart_does_not_duplicate(tmp_path):
    make_app(tmp_path)
    path = make_app(tmp_path).config["DATABASE"]
    assert sql(path, "SELECT COUNT(*) FROM projects")[0][0] == 2
    assert sql(path, "SELECT COUNT(*) FROM jobs")[0][0] == 2


def test_existing_name_is_kept(tmp_path):
    path = make_app(tmp_path, defaults=[]).config["DATABASE"]
    db.create_project(path, "Deer Crest")
    assert len(db.ensure_default_projects(path, DEFAULTS)) == 1
    rows = sql(path, "SELECT name, profile FROM projects ORDER BY id")
    assert [tuple(r) for r in rows] == [
        ("Deer Crest", "default"), ("Eagle Mountain", "eagle_cove")]
