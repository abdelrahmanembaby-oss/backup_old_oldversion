# DuckDB + Yosegi Vector Tiles Tasks

## Status Legend

- `[done]` finished and verified enough for its phase.
- `[doing]` currently being implemented.
- `[todo]` not started yet.
- `[blocked]` needs an external decision, dependency, or runtime proof.

## Phase 0 - Runtime Contract, Config, And Diagnostics

- `[done]` Review the current architecture plan against the backend/frontend code paths.
- `[done]` Add backend config for vector tile engine selection, cache TTLs, lock timeout, cache schema version, Parquet row-groups, split threshold, and MVT buffers.
- `[done]` Add explicit runtime status/error contracts for DuckDB tile readiness.
- `[done]` Add DuckDB spatial/MVT capability diagnostics for startup and health reporting.
- `[done]` Correct DuckDB `ST_AsMVTGeom` contract to use `BOX_2D` via `ST_MakeBox2D`.
- `[done]` Run focused syntax checks locally and inside Docker.
- `[done]` Rebuild backend/Celery Docker services without changing `python:3.13.2-slim`.

## Phase 1 - Metadata Constraints And Zoom Policy

- `[done]` Add `global-webmap-v1` zoom policy helper.
- `[done]` Attach zoom policy metadata to vector pipeline artifacts.
- `[done]` Drive GeoParquet compression, compression level, and row-group size from vector tile config.
- `[done]` Enforce non-null pruning columns in DuckDB/Yosegi runtime GeoParquet outputs before marking runtime ready.
- `[done]` Add deterministic ordering before the DuckDB runtime Parquet write for better row-group pruning.
- `[todo]` Add tests that reject null `bbox_*`, `min_zoom`, `max_zoom`, and `layer_name`.

## Phase 2 - Yosegi Preprocessing And File Discovery

- `[done]` Generate DuckDB/Yosegi GeoParquet artifacts with ZSTD level 1 and 50,000-row groups when DuckDB is enabled.
- `[done]` Always expose zoom-band metadata for `low_intro`, `mid_intro`, and `high_intro` when those bands have features.
- `[done]` Replace duplicated/shared band storage with `intro_zoom_pyramid`, where each feature is stored once in its first visible zoom band.
- `[done]` Read bands cumulatively at runtime: low reads `low_intro`, mid reads `low_intro + mid_intro`, high reads all intro bands.
- `[done]` Rebuild existing demo vector assets from duplicated/shared artifacts to non-overlapping intro artifacts.
- `[done]` Filter runtime files by the current `tile_version` so old DB history rows never enter DuckDB reads after rebuilds.
- `[done]` Store per-part spatial index metadata: `bbox`, `feature_min_zoom`, and `feature_max_zoom`.
- `[done]` Split each zoom band into bounded `part_0000.parquet` files using `VECTOR_TILE_PARTITION_MAX_FEATURES_PER_FILE`.
- `[done]` Write `yosegi_hints.json` for the partitioned runtime artifacts.
- `[done]` Validate pruning columns before marking `tile_runtime.status=ready`.
- `[done]` Add `boundary_lod_pyramid` for large administrative boundary assets: dissolved state features for z0-z5, dissolved county features for z6-z8, and original detail features for z9+.

## Phase 3 - DuckDB Tile Service

- `[done]` Implement dynamic MVT SQL using an explicit runtime GeoParquet path.
- `[done]` Use EPSG:4326 scalar filters and EPSG:3857 `ST_AsMVTGeom` `BOX_2D` envelopes.
- `[done]` Pre-filter runtime parquet parts from metadata before calling DuckDB.
- `[done]` Select cumulative intro bands by zoom for `intro_zoom_pyramid`.
- `[done]` Select exact boundary LOD bands by zoom for `boundary_lod_pyramid`, including canonical runtime-only LOD files.
- `[todo]` Select simplified geometry columns by zoom when present.
- `[done]` Generate safe attribute projections from whitelist/schema.
- `[done]` Return HTTP 200 MVT responses, including empty byte payloads for empty intersections.

## Phase 4 - Cache, Locking, And Resilience

- `[done]` Add Redis tile cache keys including engine, tile version, schema version, style hash, and z/x/y.
- `[done]` Add in-process tile lock coalescing with configured timeout.
- `[done]` Add short in-memory L1 cache for Redis outage/hot tiles.
- `[done]` Emit detailed logs for cache hit/miss, Redis failure, lock timeout, query failure, and rendered tiles.

## Phase 5 - API Contract

- `[done]` Extend tile access API to support `type=duckdb` only when DuckDB engine is selected and runtime is ready.
- `[done]` Return clear 409/404 diagnostics for not-ready, stale-version, or missing-artifact states.
- `[done]` Add signed tile token scope binding to asset, session, engine, tile version, and expiry.
- `[done]` Keep PMTiles path active only when `VECTOR_TILE_ENGINE=pmtiles`.

## Phase 6 - Frontend Wiring

- `[done]` Update frontend tile source hook to request the configured engine.
- `[done]` Use versioned DuckDB tile URLs returned by `get_tile_access`.
- `[todo]` Keep Griid Explorer session-scoped so `Use in Griid AI` writes to the active session storage.
- `[todo]` Verify MapLibre rendering on a real newly uploaded vector asset.

## Verification

- `[done]` Confirm Docker still uses `python:3.13.2-slim`.
- `[done]` Confirm DuckDB spatial extension exposes required MVT functions inside the container.
- `[done]` Confirm `/health` reports `vector_tiles` component status.
- `[done]` Confirm `/health` reports DuckDB engine and MVT capabilities when `VECTOR_TILE_ENGINE=duckdb`.
- `[done]` Smoke-test runtime GeoParquet generation plus DuckDB `ST_AsMVT` output inside Docker.
- `[done]` Confirm frontend production build succeeds.
- `[done]` Confirm frontend dev server responds on `http://localhost:5173`.
- `[done]` Confirm `intro_zoom_pyramid` runtime selection: `Streets` z5 reads low only, z10+ reads low+mid; Paris points z14+ reads low+mid+high.
- `[done]` Confirm current runtime file totals after rebuild: `Streets` 6 files / 2.40 MB, Paris junction points 5 files / 1.18 MB.
- `[done]` Smoke-test boundary LOD runtime generation: z0-z5 state, z6-z8 county, z9-z16 detail, with state/county stored as `tile_runtime` and detail stored as canonical `data`.
- `[done]` Smoke-test DuckDB runtime file selection for boundary LOD: z4 selects state, z7 selects county, z10 selects detail.
- `[blocked]` In-app Browser visual check could not run because the local browser automation runtime failed before opening the page (`path not found`). HTTP and production-build checks passed.
- `[todo]` Add CRS transformation regression test.
- `[todo]` Add Redis outage/cache fallback test.
- `[todo]` Add empty-tile compatibility test against MapLibre.
- `[todo]` Capture backend logs for a real `Use in Griid AI` vector flow.
