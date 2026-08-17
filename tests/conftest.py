import os
import tempfile

os.environ.setdefault("ARCGIS_CLIENT_ID", "test-client-id")
os.environ.setdefault("ARCGIS_CLIENT_SECRET", "test-client-secret")
os.environ.setdefault("ARCGIS_FEATURE_LAYER_URL", "https://example.com/FeatureServer/0")
os.environ.setdefault("DATABASE", os.path.join(tempfile.gettempdir(), "wildfire-test-import.db"))
os.environ.setdefault("AZURE_MAPS_KEY", "test-azure-maps-key")
os.environ.setdefault("GOOGLE_MAPS_KEY", "test-google-maps-key")
os.environ.setdefault("GPXZ_API_KEY", "test-gpxz-key")
