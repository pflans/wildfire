import os

from dotenv import load_dotenv

load_dotenv()

ARCGIS_TOKEN_URL = "https://www.arcgis.com/sharing/rest/oauth2/token"

ARCGIS_CLIENT_ID = os.environ["ARCGIS_CLIENT_ID"]
ARCGIS_CLIENT_SECRET = os.environ["ARCGIS_CLIENT_SECRET"]
ARCGIS_FEATURE_LAYER_URL = os.environ["ARCGIS_FEATURE_LAYER_URL"]
FLASK_SECRET_KEY = os.environ.get("FLASK_SECRET_KEY", "dev-secret-change-me")  # DEFAULT_SECRET_KEY, below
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
WILDWOODRISK_CLIENT_ID = os.environ.get("WILDWOODRISK_CLIENT_ID")
WILDWOODRISK_CLIENT_SECRET = os.environ.get("WILDWOODRISK_CLIENT_SECRET")
EAGLE_COVE_HA_LAYER_URL = os.environ.get(
    "EAGLE_COVE_HA_LAYER_URL",
    "https://services3.arcgis.com/Bn78EB0yY7n555O9/arcgis/rest/services/EagleMountainsHA/FeatureServer/3",
)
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
# and hazard markers (with photo attachments). Same ArcGIS org as ARCGIS_FEATURE_LAYER_URL,
# so they're queried with the ARCGIS_CLIENT_ID/SECRET token.
CONCERN_POLYGONS_LAYER_URL = os.environ.get(
    "CONCERN_POLYGONS_LAYER_URL",
    "https://services7.arcgis.com/ZAT56KjJmAM1sHEH/arcgis/rest/services/Recommended_Treatment/FeatureServer/25",
)
CONCERN_MARKERS_LAYER_URL = os.environ.get(
    "CONCERN_MARKERS_LAYER_URL",
    "https://services7.arcgis.com/ZAT56KjJmAM1sHEH/arcgis/rest/services/Hazards/FeatureServer/27",
)

# Authentication and permissions (auth.py). Read at app creation, so tests and deployments can
# set them in the environment before create_app(); see README, "Authentication".
DEFAULT_SECRET_KEY = "dev-secret-change-me"


def auth_settings(environ=None):
    env = os.environ if environ is None else environ
    return {
        "SESSION_COOKIE_SECURE": env.get("SESSION_COOKIE_SECURE", "").strip().lower()
        in ("1", "true", "yes", "on"),
        "SESSION_LIFETIME_HOURS": float(env.get("SESSION_LIFETIME_HOURS", "12")),
        "CSRF_TRUSTED_ORIGINS": tuple(
            o.strip().rstrip("/") for o in env.get("CSRF_TRUSTED_ORIGINS", "").split(",") if o.strip()
        ),
        "BOOTSTRAP_ADMIN_USERNAME": env.get("BOOTSTRAP_ADMIN_USERNAME") or None,
        "BOOTSTRAP_ADMIN_PASSWORD": env.get("BOOTSTRAP_ADMIN_PASSWORD") or None,
    }
