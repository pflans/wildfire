import os
import tempfile

os.environ.setdefault("ARCGIS_CLIENT_ID", "test-client-id")
os.environ.setdefault("ARCGIS_CLIENT_SECRET", "test-client-secret")
os.environ.setdefault("ARCGIS_FEATURE_LAYER_URL", "https://example.com/FeatureServer/0")
os.environ.setdefault("DATABASE", os.path.join(tempfile.gettempdir(), "wildfire-test-import.db"))
os.environ.setdefault("AZURE_MAPS_KEY", "test-azure-maps-key")
os.environ.setdefault("GOOGLE_MAPS_KEY", "test-google-maps-key")
os.environ.setdefault("GPXZ_API_KEY", "test-gpxz-key")
# Fresh databases store this as the Eagle Cove HA source layer (key 0, migration 5), so it must
# match projects_support.HA_LAYER_URL.
os.environ["EAGLE_COVE_HA_LAYER_URL"] = "https://example.test/ha/FeatureServer/0"
# Tests use the faked ARCGIS client credentials, not a real API key from .env.
os.environ["ARCGIS_API_KEY"] = ""
# Tests start from an empty project list; test_default_projects covers the startup projects.
os.environ["DEFAULT_PROJECTS"] = "0"
