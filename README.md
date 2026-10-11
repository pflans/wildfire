# Wildfire Field Data Sync

A basic Flask app that syncs records from an ArcGIS Online Feature Layer (populated via the Field Maps app) into a local SQLite database.

## Setup

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env`:

- `ARCGIS_CLIENT_ID` / `ARCGIS_CLIENT_SECRET` — from an ArcGIS Online **Application** item. In ArcGIS Online: Content → New Item → Application, then note the Client ID and generate a Client Secret under the item's Settings → Credentials.
- `ARCGIS_FEATURE_LAYER_URL` — the REST URL of the specific layer you want to sync, ending in `/FeatureServer/<layer index>` (e.g. `.../FeatureServer/0`).
- `FLASK_SECRET_KEY` — any random string, used to sign flash messages.
- `AZURE_MAPS_KEY` — subscription key from an Azure Maps account (Azure Portal → create a "Maps" resource → Settings → Authentication). Used for the outlined parcel/building map image.
- `GOOGLE_MAPS_KEY` — API key from a Google Cloud project with the **Street View Static API** enabled and billing set up. Used for the front-of-house photo.

**Sharing note:** this app authenticates as the Application item itself (OAuth client-credentials / "app login"), not as the ArcGIS user who owns the layer. If the layer is only privately shared with that user, syncing may fail with a permissions error — make sure the layer (or explicit access to the Application item) is shared appropriately in ArcGIS Online.

### Parcel data

`data/Parcels_Summit_County-1708208589039504075.geojson` is Summit County, UT parcel polygon data (visible via the `CoParcel_URL` field in the file: `maps.summitcounty.org`). Re-download an updated copy from Summit County GIS / Utah AGRC open data if needed. This file is large and gitignored — not committed.

### Building footprint data (one-time setup)

Building footprints come from Microsoft's free, open [US Building Footprints](https://github.com/microsoft/USBuildingFootprints) dataset — not a live API. A small pre-filtered extract for this property is already committed at `data/building_footprints_extract.geojson`, so most setups don't need to redo this. To regenerate it (e.g. after moving to a different property):

```bash
curl -L -o data/Utah.geojson.zip https://minedbuildings.z5.web.core.windows.net/legacy/usbuildings-v2/Utah.geojson.zip
unzip data/Utah.geojson.zip -d data/
pip install -r requirements-dev.txt   # for ijson
python3 scripts/filter_building_footprints.py data/Utah.geojson data/building_footprints_extract.geojson --lat <LAT> --lon <LON>
```

The raw `Utah.geojson` (~300MB) and its zip are gitignored — safe to delete after generating the extract.

## Run

```bash
python app.py
# or
flask --app app run
```

Both start the server with debug mode and hot reload on (`.flaskenv` sets `FLASK_DEBUG=1`, so it applies regardless of which command you use) — the server restarts automatically when you edit a `.py` file, and templates reload on every request with no restart needed. Visit `http://127.0.0.1:5000/`, click **Sync Now** to pull the latest record from ArcGIS, then click **Generate Property Report** to produce the outlined map image, Street View photo, parcel acreage, and building footprint size.

## Export and download API

Server-side PDF export uses headless Chromium through Playwright. Install the browser once:

```bash
playwright install --with-deps chromium
```

Without it, the HTML endpoints still work and PDF requests return `503`.

| Endpoint | Returns |
| --- | --- |
| `GET /api/reports/<objectid>/export?format=html` | Report as a zipped HTML bundle (same output as **Export Report**) |
| `GET /api/reports/<objectid>/export?format=pdf` | Report as a PDF |
| `GET /api/reports/<objectid>/export?version=<n>&format=...` | A specific earlier generation of the report |
| `GET /api/reports/<objectid>/versions` | JSON list of report versions with download URLs |
| `GET /api/batches` | JSON list of batches in `export/` (for example `eagle_cove`) |
| `GET /api/batches/<name>/export` | Zip of every report in the batch, plus its summary sheet |
| `GET /api/batches/<name>/summary?format=html\|pdf` | The batch summary sheet (`export/<name>_summary.html`) |

Each **Generate Report** run is saved as a new version. Its images are kept in `static/generated/versions/`.

## Tests

```bash
pip install -r requirements-dev.txt
pytest
```
