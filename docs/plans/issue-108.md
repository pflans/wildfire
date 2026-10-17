# ArcGIS layers 1/2: batches import any Eagle Cove-schema layer
status: approved
audit: not-required
issue: #108 (part 1 of 2 for #107)

## Goal
Let a batch import any ArcGIS feature layer with the Eagle Cove HA schema, not only
`config.EAGLE_COVE_HA_LAYER_URL`. The batch stores its source layer; sync, re-sync and report
generation read it from the batch.

## Out of scope
- Listing the org's layers and the New batch modal picker (part 2).
- The Eagle Cove related layers (Home Hardening, Trim Trees, Tree Removal) stay in config.
- `scripts/generate_eagle_cove_summary.py` keeps fetching the configured layer.

## Design
- Migration 5 adds `source_layers (key INTEGER PRIMARY KEY, url TEXT UNIQUE, created_at)` and
  `batches.source_layer_key`. The Eagle Cove HA layer is inserted with key 0 and every existing
  eagle_cove batch points at it.
- Objectid namespace: a feature with layer OBJECTID n in layer k is stored as
  `-(k * 2**32 + n)`. Key 0 keeps the current `-n`, so existing objectids do not change.
  ArcGIS OBJECTIDs are 32-bit; features with larger ids are skipped. Rejected: a source-key
  column on features/reports, because objectid is the key of features, reports and every API
  route, and a composite key would touch most of db.py.
- An eagle_cove batch holds properties of one layer. A batch made from objectids takes the
  layer of those objectids; a plain eagle_cove batch defaults to key 0.
- `POST /api/v1/batches` takes `source` as a layer URL (`eagle_cove_ha` stays as a shorthand
  for the configured layer). The API fetches the layer metadata with the WILDWOODRISK
  credentials and needs a point feature layer with BuildingID, ParcelID and UTAddPtID.
- `sync_batch_source` reads the batch's layer URL and key from the database. `missing` only
  counts reports of that layer.
- Generation and the summary sheet already read features by objectid; they need no layer URL.

## Size
Estimated changed lines: ~450 (logic ~200, tests ~200, openapi/types ~50).

## Done criteria
- [ ] Migration keeps Eagle Cove objectids and points existing eagle_cove batches at key 0.
- [ ] Creating a batch from a second layer URL stores it and queues a sync.
- [ ] Unreachable layers and layers without the required fields are rejected with 422/502.
- [ ] Sync and re-sync of a second layer store features in its own namespace, without
      collisions with Eagle Cove objectids.
- [ ] Generation and the summary sheet work for a second-layer batch.
- [ ] Full test suite passes.

## Risks
- A layer whose URL changes form (trailing slash, query) gets a new key; URLs are normalized
  by stripping whitespace and trailing slashes.
