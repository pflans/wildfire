import os
import tempfile

os.environ.setdefault("WILDWOODRISK_CLIENT_ID", "test-client-id")
os.environ.setdefault("WILDWOODRISK_CLIENT_SECRET", "test-client-secret")
os.environ.setdefault("ARCGIS_FEATURE_LAYER_URL", "https://example.com/FeatureServer/0")
os.environ.setdefault("DATABASE", os.path.join(tempfile.gettempdir(), "wildfire-test-import.db"))
os.environ.setdefault("AZURE_MAPS_KEY", "test-azure-maps-key")
os.environ.setdefault("GOOGLE_MAPS_KEY", "test-google-maps-key")
os.environ.setdefault("GPXZ_API_KEY", "test-gpxz-key")
# Fresh databases store this as the Eagle Cove HA source layer (key 0, migration 5), so it must
# match batches_support.HA_LAYER_URL.
os.environ["EAGLE_COVE_HA_LAYER_URL"] = "https://example.test/ha/FeatureServer/0"
# Tests use the faked WILDWOODRISK client credentials, not a real API key from .env.
os.environ["WILDWOODRISK_API_KEY"] = ""
# Tests start from an empty batch list; test_default_batches covers the startup batches.
os.environ["DEFAULT_BATCHES"] = "0"
