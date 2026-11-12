import os

from dotenv import load_dotenv

load_dotenv()

ARCGIS_SHARING_URL = "https://www.arcgis.com/sharing/rest"
ARCGIS_TOKEN_URL = f"{ARCGIS_SHARING_URL}/oauth2/token"

# Only the legacy single-layer resync (resync=true on a default-source report) reads this. Projects
# sync from their own source layers, so it can stay unset.
ARCGIS_FEATURE_LAYER_URL = os.environ.get("ARCGIS_FEATURE_LAYER_URL")
FLASK_SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", "dev-secret-change-me")
DATABASE = os.environ.get("DATABASE", "wildfire.db")
STORAGE_DIR = os.environ.get("STORAGE_DIR", "storage")

# Background jobs (worker.py). JOB_STALE_AFTER_S must exceed 3x JOB_HEARTBEAT_S.
JOB_TIMEOUT_S = float(os.environ.get("JOB_TIMEOUT_S", "900"))
JOB_HEARTBEAT_S = float(os.environ.get("JOB_HEARTBEAT_S", "10"))
JOB_STALE_AFTER_S = float(os.environ.get("JOB_STALE_AFTER_S", "120"))
JOB_POLL_INTERVAL_S = float(os.environ.get("JOB_POLL_INTERVAL_S", "2"))
JOB_RETRY_BASE_S = float(os.environ.get("JOB_RETRY_BASE_S", "30"))

AZURE_MAPS_KEY = os.environ["AZURE_MAPS_KEY"]
GOOGLE_MAPS_KEY = os.environ["GOOGLE_MAPS_KEY"]
GPXZ_API_KEY = os.environ["GPXZ_API_KEY"]
GPXZ_RESOLUTION_M = float(os.environ.get("GPXZ_RESOLUTION_M", "1"))
GPXZ_PAD_M = float(os.environ.get("GPXZ_PAD_M", "15"))
PARCELS_GEOJSON_PATH = os.environ.get(
    "PARCELS_GEOJSON_PATH", "data/Parcels_Summit_County-1708208589039504075.geojson"
)
WASATCH_PARCELS_GEOJSON_PATH = os.environ.get(
    "WASATCH_PARCELS_GEOJSON_PATH", "data/Parcels_Wasatch_-497765299433314507.geojson"
)
# Every county parcel file, searched in order by the parcel lookups (#127). A missing file is
# skipped with a warning.
PARCELS_GEOJSON_PATHS = [PARCELS_GEOJSON_PATH, WASATCH_PARCELS_GEOJSON_PATH]
# The counties' public parcel layers with owner names, looked up by parcel ID for vacant land
# reports (see parcel_owner).
SUMMIT_OWNERS_LAYER_URL = os.environ.get(
    "SUMMIT_OWNERS_LAYER_URL",
    "https://maps.summitcounty.org/arcgis/rest/services/Maps/ParcelQuery/MapServer/0",
)
WASATCH_OWNERS_LAYER_URL = os.environ.get(
    "WASATCH_OWNERS_LAYER_URL",
    "https://maps.wasatch.utah.gov/arcgis/rest/services/MapLayers/Web_Map_Parcels/MapServer/20",
)
BUILDING_FOOTPRINTS_PATH = os.environ.get(
    "BUILDING_FOOTPRINTS_PATH", "data/building_footprints_extract.geojson"
)
BUILDING_FOOTPRINTS_LAYER_URL = os.environ.get(
    "BUILDING_FOOTPRINTS_LAYER_URL",
    "https://services1.arcgis.com/99lidPhWCzftIe9K/arcgis/rest/services/Buildings/FeatureServer/0",
)
WUI_LAYER_URL = os.environ.get(
    "WUI_LAYER_URL",
    "https://services.arcgis.com/ZzrwjTRez6FJiOq4/arcgis/rest/services/Utah_High_Risk_WUI_Properties/FeatureServer/1",
)
FIRE_STATIONS_LAYER_URL = os.environ.get(
    "FIRE_STATIONS_LAYER_URL",
    "https://services1.arcgis.com/99lidPhWCzftIe9K/ArcGIS/rest/services/FireStations/FeatureServer/0",
)
FIRE_PERIMETERS_LAYER_URL = os.environ.get(
    "FIRE_PERIMETERS_LAYER_URL",
    "https://services3.arcgis.com/T4QMspbfLg3qTGWY/arcgis/rest/services/"
    "InterAgencyFirePerimeterHistory_All_Years_View/FeatureServer/0",
)
WORLD_IMAGERY_LAYER_URL = os.environ.get(
    "WORLD_IMAGERY_LAYER_URL",
    "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer",
)
ARCGIS_CLIENT_ID = os.environ.get("ARCGIS_CLIENT_ID")
ARCGIS_CLIENT_SECRET = os.environ.get("ARCGIS_CLIENT_SECRET")
# An API key credential for the same org, used instead of the client id/secret when set. The
# client credentials token of an ArcGIS Online org app only sees public content, so it cannot
# list the org's layers or read private ones; an API key with item access can.
ARCGIS_API_KEY = os.environ.get("ARCGIS_API_KEY")
EAGLE_COVE_HA_LAYER_URL = os.environ.get(
    "EAGLE_COVE_HA_LAYER_URL",
    "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/EagleMountainsHA2/FeatureServer/3",
)
DEER_CREST_LAYER_URL = os.environ.get(
    "DEER_CREST_LAYER_URL",
    "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/DC_HomeAssesments2/FeatureServer/43",
)
# Projects the app creates at startup when no project has their name: (name, source layer), the
# source being a layer URL or db.EAGLE_COVE_SOURCE. Each queues a sync_project_source job.
# DEFAULT_PROJECTS=0 turns this off.
DEFAULT_PROJECTS = [
    ("Eagle Mountain", "eagle_cove_ha"),
    ("Deer Crest", DEER_CREST_LAYER_URL),
] if os.environ.get("DEFAULT_PROJECTS", "1") != "0" else []
EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH = os.environ.get(
    "EAGLE_COVE_FOOTPRINTS_GEOJSON_PATH", "data/building_footprints_eagle_cove.geojson"
)
# Point layers from the Eagle Mountain web map that field crews fill in per property.
# Each links to an assessment by its BuildingID attribute. The summary sheet shows a
# count per layer for each property, in this order, under these column labels.
EAGLE_COVE_RELATED_LAYERS = [
    ("Home Hardening", os.environ.get(
        "EAGLE_COVE_HOME_HARDENING_LAYER_URL",
        "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/HomeHardening/FeatureServer/13",
    )),
    ("Trim Trees", os.environ.get(
        "EAGLE_COVE_TRIM_TREES_LAYER_URL",
        "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/TrimTrees/FeatureServer/2",
    )),
    ("Tree Removal", os.environ.get(
        "EAGLE_COVE_TREE_REMOVAL_LAYER_URL",
        "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/TreeRemoval/FeatureServer/1",
    )),
]
# Field Maps layers for the "locations of concern" on the reference map: treatment polygons
# and hazard markers (with photo attachments), in the WildwoodRisk org like the project source
# layers (arcgis_client.wildwood_token).
CONCERN_POLYGONS_LAYER_URL = os.environ.get(
    "CONCERN_POLYGONS_LAYER_URL",
    "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/Recommended_Treatment/FeatureServer/25",
)
CONCERN_MARKERS_LAYER_URL = os.environ.get(
    "CONCERN_MARKERS_LAYER_URL",
    "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/Observations/FeatureServer/27",
)
# Field Maps point layer of general notes on the Deer Crest vacant lots. Its photos are offered
# for the cover (#240). On vacant land reports its text is the Existing Lot Conditions and its
# photos follow that page (#242); the notes are not drawn on the map.
GENERAL_NOTES_LAYER_URL = os.environ.get(
    "GENERAL_NOTES_LAYER_URL",
    "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/DeerCrestVancantLots_GENERALNOTES/FeatureServer/0",
)

# AI edit and summary functions (ai_client.py). The app runs with AI off when there is no
# ANTHROPIC_API_KEY, or when AI_ENABLED is set to 0/false.
ANTHROPIC_API_KEY = os.environ.get("ANTHROPIC_API_KEY")
AI_ENABLED = bool(ANTHROPIC_API_KEY) and os.environ.get("AI_ENABLED", "1").lower() not in ("0", "false", "no", "off")
AI_MODEL = os.environ.get("AI_MODEL", "claude-sonnet-5-5")
AI_MAX_TOKENS = int(os.environ.get("AI_MAX_TOKENS", "16000"))
AI_MAX_RETRIES = int(os.environ.get("AI_MAX_RETRIES", "4"))
# Seconds between checks of a submitted Message Batch (ai_summary_batch jobs, #174).
AI_BATCH_POLL_S = float(os.environ.get("AI_BATCH_POLL_S", "60"))
