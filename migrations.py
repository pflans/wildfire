"""Small versioned migration runner for the SQLite database.

Each migration runs in its own BEGIN IMMEDIATE transaction together with its
schema_migrations row, so a failure leaves the DB at the previous version and
concurrent starters serialize on the write lock.

IMPORTANT: migration functions must use conn.execute(...) one statement at a
time. NEVER use executescript: it issues an implicit COMMIT first, which would
break the per-migration transaction.

The connection passed in must have isolation_level=None (manual transactions).
"""

import json
import os
import sqlite3
from datetime import datetime, timezone

DATA_COLUMNS = (
    "parcel_acres",
    "building_sqft",
    "map_image_path",
    "streetview_image_path",
    "streetview_status",
    "generated_at",
    "in_wui_zone",
    "fire_station_distance_mi",
    "fire_station_name",
    "historical_fires_json",
    "site_slope_building_deg",
    "site_slope_parcel_deg",
    "locations_of_concern_json",
)

_BASELINE_ADDED_COLUMNS = (
    ("in_wui_zone", "INTEGER"),
    ("fire_station_distance_mi", "REAL"),
    ("fire_station_name", "TEXT"),
    ("historical_fires_json", "TEXT"),
    ("site_slope_building_deg", "REAL"),
    ("site_slope_parcel_deg", "REAL"),
    ("locations_of_concern_json", "TEXT"),
)


# Same as config.EAGLE_COVE_HA_LAYER_URL (a test keeps them equal). Copied, not imported, so
# migrations do not pull in config, which needs every API key set.
EAGLE_COVE_HA_LAYER_URL = os.environ.get(
    "EAGLE_COVE_HA_LAYER_URL",
    "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/EagleMountainsHA2/FeatureServer/3",
)

# The layer Eagle Cove imported from before EagleMountainsHA2 replaced it (#126).
EAGLE_COVE_OLD_HA_LAYER_URL = (
    "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/EagleMountainsHA/FeatureServer/3"
)


def _now():
    return datetime.now(timezone.utc).isoformat()


def _baseline(conn):
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS features (
            objectid   INTEGER PRIMARY KEY,
            attributes TEXT NOT NULL,
            lat        REAL,
            lon        REAL,
            synced_at  TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS property_reports (
            objectid               INTEGER PRIMARY KEY,
            parcel_acres           REAL,
            building_sqft          REAL,
            map_image_path         TEXT,
            streetview_image_path  TEXT,
            streetview_status      TEXT,
            generated_at           TEXT NOT NULL,
            in_wui_zone            INTEGER,
            fire_station_distance_mi REAL,
            fire_station_name      TEXT,
            historical_fires_json  TEXT,
            site_slope_building_deg REAL,
            site_slope_parcel_deg  REAL,
            locations_of_concern_json TEXT
        )
        """
    )
    existing = {r[1] for r in conn.execute("PRAGMA table_info(property_reports)")}
    for name, ctype in _BASELINE_ADDED_COLUMNS:
        if name not in existing:
            conn.execute(f"ALTER TABLE property_reports ADD COLUMN {name} {ctype}")


def _report_versions(conn):
    conn.execute(
        """
        CREATE TABLE batches (
            id         INTEGER PRIMARY KEY,
            name       TEXT NOT NULL UNIQUE,
            profile    TEXT NOT NULL DEFAULT 'default',
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE reports (
            id         INTEGER PRIMARY KEY,
            objectid   INTEGER NOT NULL,
            batch_id   INTEGER NULL REFERENCES batches(id),
            profile    TEXT NULL,
            status     TEXT NOT NULL DEFAULT 'draft'
                CHECK (status IN ('draft','queued','generating','ready','failed','archived')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    conn.execute("CREATE UNIQUE INDEX reports_objectid_uq ON reports(objectid)")
    conn.execute("CREATE INDEX reports_batch_id_idx ON reports(batch_id)")
    conn.execute(
        """
        CREATE TABLE report_versions (
            id         INTEGER PRIMARY KEY,
            report_id  INTEGER NOT NULL REFERENCES reports(id),
            version    INTEGER NOT NULL,
            parcel_acres           REAL,
            building_sqft          REAL,
            map_image_path         TEXT,
            streetview_image_path  TEXT,
            streetview_status      TEXT,
            generated_at           TEXT NOT NULL,
            in_wui_zone            INTEGER,
            fire_station_distance_mi REAL,
            fire_station_name      TEXT,
            historical_fires_json  TEXT,
            site_slope_building_deg REAL,
            site_slope_parcel_deg  REAL,
            locations_of_concern_json TEXT,
            source_attributes_json TEXT NULL,
            storage_path TEXT NULL,
            created_by   TEXT NULL,
            created_at   TEXT NOT NULL,
            UNIQUE(report_id, version)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE report_overrides (
            id         INTEGER PRIMARY KEY,
            report_id  INTEGER NOT NULL REFERENCES reports(id),
            field      TEXT NOT NULL,
            value_json TEXT NOT NULL,
            created_by TEXT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(report_id, field)
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE audit_events (
            id          INTEGER PRIMARY KEY,
            occurred_at TEXT NOT NULL,
            actor       TEXT NULL,
            action      TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id   INTEGER NULL,
            report_id   INTEGER NULL REFERENCES reports(id),
            batch_id    INTEGER NULL REFERENCES batches(id),
            details_json TEXT NULL
        )
        """
    )
    conn.execute("CREATE INDEX audit_events_report_idx ON audit_events(report_id, id)")
    conn.execute("CREATE INDEX audit_events_batch_idx ON audit_events(batch_id, id)")
    conn.execute(
        """
        CREATE TRIGGER audit_events_no_update BEFORE UPDATE ON audit_events
        BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END
        """
    )
    conn.execute(
        """
        CREATE TRIGGER audit_events_no_delete BEFORE DELETE ON audit_events
        BEGIN SELECT RAISE(ABORT, 'audit_events is append-only'); END
        """
    )
    conn.execute(
        """
        CREATE TABLE jobs (
            id           INTEGER PRIMARY KEY,
            type         TEXT NOT NULL,
            report_id    INTEGER NULL REFERENCES reports(id),
            batch_id     INTEGER NULL REFERENCES batches(id),
            payload_json TEXT NOT NULL DEFAULT '{}',
            status       TEXT NOT NULL DEFAULT 'queued'
                CHECK (status IN ('queued','running','succeeded','failed','cancelled')),
            attempts     INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 3,
            run_after    TEXT NULL,
            worker_id    TEXT NULL,
            heartbeat_at TEXT NULL,
            progress_json TEXT NULL,
            error        TEXT NULL,
            created_at   TEXT NOT NULL,
            started_at   TEXT NULL,
            finished_at  TEXT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE UNIQUE INDEX jobs_one_active_per_report ON jobs(report_id)
        WHERE report_id IS NOT NULL AND status IN ('queued','running')
        """
    )
    conn.execute(
        """
        CREATE UNIQUE INDEX jobs_one_active_per_batch ON jobs(batch_id)
        WHERE report_id IS NULL AND batch_id IS NOT NULL AND status IN ('queued','running')
        """
    )
    conn.execute("CREATE INDEX jobs_status_run_after_idx ON jobs(status, run_after)")

    # Backfill: name every column explicitly (legacy shapes vary).
    cols = ", ".join(DATA_COLUMNS)
    legacy_rows = conn.execute(
        f"SELECT objectid, {cols} FROM property_reports ORDER BY objectid"
    ).fetchall()
    placeholders = ", ".join("?" for _ in DATA_COLUMNS)
    for row in legacy_rows:
        objectid = row[0]
        data = tuple(row[1:])
        generated_at = row[1 + DATA_COLUMNS.index("generated_at")]
        cur = conn.execute(
            "INSERT INTO reports (objectid, batch_id, profile, status, created_at, updated_at) "
            "VALUES (?, NULL, NULL, 'ready', ?, ?)",
            (objectid, generated_at, generated_at),
        )
        report_id = cur.lastrowid
        conn.execute(
            f"INSERT INTO report_versions (report_id, version, {cols}, "
            f"source_attributes_json, storage_path, created_by, created_at) "
            f"VALUES (?, 1, {placeholders}, NULL, NULL, NULL, ?)",
            (report_id, *data, generated_at),
        )
        conn.execute(
            "INSERT INTO audit_events (occurred_at, actor, action, entity_type, entity_id, "
            "report_id, batch_id, details_json) "
            "VALUES (?, 'system:migration', 'report.migrated', 'report', ?, ?, NULL, ?)",
            (
                _now(),
                report_id,
                report_id,
                json.dumps({"legacy_table": "property_reports", "objectid": objectid}),
            ),
        )

    conn.execute("ALTER TABLE property_reports RENAME TO property_reports_legacy")


def _version_overrides(conn):
    # The report's overrides when the version was generated, as a JSON object of field to value
    # (#89). NULL for older versions and for versions generated without overrides.
    conn.execute("ALTER TABLE report_versions ADD COLUMN overrides_json TEXT NULL")


def _cover_image(conn):
    # The report's cover selection (#114): 'streetview' (the default) or 'upload', and the
    # uploaded image's path under STORAGE_DIR (kept when switching back to Street View). Each
    # version snapshots the uploaded cover as its own file, cover_image_path relative to the
    # version directory; NULL means the version's cover is its Street View photo.
    conn.execute(
        "ALTER TABLE reports ADD COLUMN cover_source TEXT NOT NULL DEFAULT 'streetview' "
        "CHECK (cover_source IN ('streetview', 'upload'))"
    )
    conn.execute("ALTER TABLE reports ADD COLUMN cover_upload_path TEXT NULL")
    conn.execute("ALTER TABLE report_versions ADD COLUMN cover_image_path TEXT NULL")


def _source_layers(conn):
    # The ArcGIS layers batches import from (#108). A layer's key namespaces its features'
    # objectids (see db.layer_objectid). The Eagle Cove HA layer has key 0, which keeps its
    # features' existing objectids, and every existing eagle_cove batch imports from it.
    conn.execute(
        """
        CREATE TABLE source_layers (
            key        INTEGER PRIMARY KEY,
            url        TEXT NOT NULL UNIQUE,
            created_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "INSERT INTO source_layers (key, url, created_at) VALUES (0, ?, ?)",
        (EAGLE_COVE_HA_LAYER_URL.strip().rstrip("/"), _now()),
    )
    conn.execute(
        "ALTER TABLE batches ADD COLUMN source_layer_key INTEGER NULL "
        "REFERENCES source_layers(key)"
    )
    conn.execute("UPDATE batches SET source_layer_key = 0 WHERE profile = 'eagle_cove'")


def _batch_template(conn):
    # The report template a batch's reports render with (#141): 'home' (the full home
    # assessment) or 'vacant_land' (a short report for lots without buildings).
    conn.execute(
        "ALTER TABLE batches ADD COLUMN template TEXT NOT NULL DEFAULT 'home' "
        "CHECK (template IN ('home', 'vacant_land'))"
    )


def _map_layers(conn):
    # Whether the reference map draws parcels and building footprints (#133). On reports, NULL
    # means "use the default" (shown); on versions, what that version's map drew (NULL for
    # versions from before this migration, which drew both).
    for table in ("reports", "report_versions"):
        for column in ("map_show_parcels", "map_show_footprints"):
            conn.execute(
                f"ALTER TABLE {table} ADD COLUMN {column} INTEGER NULL "
                f"CHECK ({column} IN (0, 1))"
            )


def _batch_prepared_for(conn):
    # Who a batch's reports are prepared for (#143), e.g. an HOA; shown on the vacant land
    # cover. NULL leaves it out.
    conn.execute("ALTER TABLE batches ADD COLUMN prepared_for TEXT NULL")


def _eagle_cove_ha2(conn):
    # EagleMountainsHA2 replaces EagleMountainsHA (#126) with the same features, OBJECTIDs and
    # BuildingIDs, so key 0 (and its objectids) moves to the new URL and existing batches
    # re-sync from it. Skipped when the new URL is already another layer's (UNIQUE url).
    url = EAGLE_COVE_HA_LAYER_URL.strip().rstrip("/")
    conn.execute(
        "UPDATE source_layers SET url = ? WHERE key = 0 AND url = ? "
        "AND NOT EXISTS (SELECT 1 FROM source_layers WHERE url = ?)",
        (url, EAGLE_COVE_OLD_HA_LAYER_URL, url),
    )


def _ai_results(conn):
    # Every AI edit or summary result with its provenance (#169). Keyed on (report_id, function,
    # prompt_version, model); a forced re-run adds a row, and the latest row is the result.
    # input_hash is the SHA-256 of the payload it was generated from, for staleness.
    conn.execute(
        """
        CREATE TABLE ai_results (
            id                 INTEGER PRIMARY KEY,
            report_id          INTEGER NOT NULL REFERENCES reports(id),
            function           TEXT NOT NULL CHECK (function IN ('edit-findings', 'summary')),
            prompt_version     TEXT NOT NULL,
            model              TEXT NOT NULL,
            input_hash         TEXT NOT NULL,
            output_json        TEXT NOT NULL,
            user_message       TEXT NOT NULL,
            input_tokens       INTEGER NOT NULL,
            output_tokens      INTEGER NOT NULL,
            cache_read_tokens  INTEGER NOT NULL DEFAULT 0,
            cache_write_tokens INTEGER NOT NULL DEFAULT 0,
            flags_json         TEXT NOT NULL DEFAULT '[]',
            status             TEXT NOT NULL DEFAULT 'pending_review'
                CHECK (status IN ('pending_review', 'accepted', 'rejected')),
            created_by         TEXT NULL,
            created_at         TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX ai_results_key_idx "
        "ON ai_results(report_id, function, prompt_version, model, id)"
    )
    # One row per AI-written report field (an item finding, recommendation or notes, a report
    # note, a summary paragraph). original_text is the assessor's text (NULL for summary
    # paragraphs, which have none), ai_text what the AI wrote, text what the report shows now.
    # The AI never overwrites original_text.
    conn.execute(
        """
        CREATE TABLE ai_fields (
            id            INTEGER PRIMARY KEY,
            report_id     INTEGER NOT NULL REFERENCES reports(id),
            field         TEXT NOT NULL,
            result_id     INTEGER NOT NULL REFERENCES ai_results(id),
            original_text TEXT NULL,
            ai_text       TEXT NOT NULL,
            text          TEXT NOT NULL,
            updated_by    TEXT NULL,
            updated_at    TEXT NOT NULL,
            UNIQUE(report_id, field)
        )
        """
    )


def _version_lookup_failures(conn):
    # Data lookups that failed while generating the version (e.g. the locations of concern
    # layers returning 403), as a JSON list of messages, so the editor can flag them. NULL
    # when none failed, and for versions from before this migration.
    conn.execute("ALTER TABLE report_versions ADD COLUMN lookup_failures_json TEXT NULL")


def _map_zoom(conn):
    # The reference map's zoom level (#134). On reports, NULL means "use the default"
    # (mapping.DEFAULT_ZOOM); on versions, the zoom that version's map used (NULL for versions
    # from before this migration, which used the default).
    for table in ("reports", "report_versions"):
        conn.execute(f"ALTER TABLE {table} ADD COLUMN map_zoom INTEGER NULL")


def _projects(conn):
    # Batches are called projects. Renaming the table rewrites the foreign keys that point at
    # it, and renaming a column rewrites the indexes on it, including the partial index's WHERE.
    # The indexes and the queued or finished project jobs take the new names too. Audit events
    # are append-only, so events from before this migration keep their batch.* actions.
    conn.execute("ALTER TABLE batches RENAME TO projects")
    for table in ("reports", "audit_events", "jobs"):
        conn.execute(f"ALTER TABLE {table} RENAME COLUMN batch_id TO project_id")
    conn.execute("DROP INDEX reports_batch_id_idx")
    conn.execute("CREATE INDEX reports_project_id_idx ON reports(project_id)")
    conn.execute("DROP INDEX audit_events_batch_idx")
    conn.execute("CREATE INDEX audit_events_project_idx ON audit_events(project_id, id)")
    conn.execute("DROP INDEX jobs_one_active_per_batch")
    conn.execute(
        """
        CREATE UNIQUE INDEX jobs_one_active_per_project ON jobs(project_id)
        WHERE report_id IS NULL AND project_id IS NOT NULL AND status IN ('queued','running')
        """
    )
    for old, new in (("sync_batch_source", "sync_project_source"),
                     ("batch_summary", "project_summary")):
        conn.execute("UPDATE jobs SET type = ? WHERE type = ?", (new, old))


def _general_notes(conn):
    # The version's GENERAL NOTES points with their photo files (#240), JSON like
    # locations_of_concern_json; NULL for versions without any. reports.cover_photo is the key
    # ("<feature id>/<n>") of the report photo the uploaded cover was copied from, NULL for a
    # file the user uploaded.
    conn.execute("ALTER TABLE report_versions ADD COLUMN general_notes_json TEXT NULL")
    conn.execute("ALTER TABLE reports ADD COLUMN cover_photo TEXT NULL")


def _version_property_owner(conn):
    # The parcel's owner from the county's parcel layer (see parcel_owner), looked up when a
    # vacant land version is generated; NULL when not looked up or not found.
    conn.execute("ALTER TABLE report_versions ADD COLUMN property_owner TEXT NULL")


MIGRATIONS = [
    (1, "baseline", _baseline),
    (2, "report_versions", _report_versions),
    (3, "version_overrides", _version_overrides),
    (4, "cover_image", _cover_image),
    (5, "source_layers", _source_layers),
    (6, "batch_template", _batch_template),
    (7, "map_layers", _map_layers),
    (8, "batch_prepared_for", _batch_prepared_for),
    (9, "eagle_cove_ha2", _eagle_cove_ha2),
    (10, "ai_results", _ai_results),
    (11, "version_lookup_failures", _version_lookup_failures),
    (12, "map_zoom", _map_zoom),
    (13, "projects", _projects),
    (14, "general_notes", _general_notes),
    (15, "version_property_owner", _version_property_owner),
]


def apply_migrations(conn):
    """Apply pending migrations. conn must have isolation_level=None."""
    for version, name, fn in list(MIGRATIONS):
        conn.execute("BEGIN IMMEDIATE")
        try:
            conn.execute(
                "CREATE TABLE IF NOT EXISTS schema_migrations ("
                "version INTEGER PRIMARY KEY, name TEXT NOT NULL, applied_at TEXT NOT NULL)"
            )
            applied = {r[0] for r in conn.execute("SELECT version FROM schema_migrations")}
            known_max = max(v for v, _, _ in MIGRATIONS)
            if applied and max(applied) > known_max:
                raise RuntimeError(
                    f"database schema version {max(applied)} is newer than "
                    f"the code (highest known migration is {known_max})"
                )
            if version not in applied:
                fn(conn)
                conn.execute(
                    "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (version, name, _now()),
                )
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
