# DuckDB + Yosegi Vector Tiles Architecture

Last updated: 2026-05-26

This document explains the current GriidAi vector tile architecture using DuckDB runtime artifacts. It covers the full path from vector upload to MapLibre rendering, and gives Backend and Frontend teams a single reference for what is implemented today and what is planned next.

## Executive Summary

The current pipeline builds a tile-specific GeoParquet runtime artifact for every vector asset during ingestion. This runtime file stores geometry in EPSG:4326 and includes pruning columns such as `bbox_xmin`, `bbox_xmax`, `min_zoom`, `max_zoom`, and `layer_name`.

At map-render time, the Frontend requests a tile access URL from `get_tile_access`. MapLibre then requests MVT/PBF tiles from an internal Backend endpoint. The Backend uses DuckDB `read_parquet()` plus `ST_AsMVTGeom` / `ST_AsMVT` to generate vector tiles dynamically, with Redis and in-process L1 caching to reduce backend load.

The runtime layout is always partitioned logically. Every vector asset gets `low`, `mid`, and `high` zoom-band metadata so DuckDB can choose files by zoom without wildcards. Physical Parquet storage is deduplicated: when the logical bands contain the same features, the pipeline writes one `zoom_band=shared` set of parts and all logical bands reference those same `runtime_path_ids`. When bands differ, each band gets its own physical `zoom_band=low/mid/high` parts. Each physical band can still be split into bounded `part_0000.parquet` files using `VECTOR_TILE_PARTITION_MAX_FEATURES_PER_FILE`. Each part stores a metadata index with `bbox`, `feature_min_zoom`, and `feature_max_zoom`, so the Backend can discard irrelevant parts before DuckDB calls `read_parquet()`.

## Current State

Implemented today:

- `VECTOR_TILE_ENGINE=duckdb` makes the Frontend request DuckDB tile access.
- A vector asset is map-ready when `tile_runtime.status=ready` and a `duckdb_tile_runtime` artifact exists.
- New vector assets use `layout=zoom_pyramid` in `asset.metadata_.tile_runtime`.
- `layout=zoom_pyramid` uses explicit runtime artifacts. Identical logical bands use `partition_strategy=shared_zoom_pyramid_refs` and physical `zoom_band=shared` files; different bands use `partition_strategy=zoom_pyramid` and physical `zoom_band=low/mid/high` files.
- Each runtime part has a spatial index in AssetFile metadata and in `tile_runtime.zoom_bands[].parts`.
- Tile rendering filters parts by requested tile bbox and zoom before creating the DuckDB `read_parquet()` list.
- Existing older `layout=single_file` assets remain readable for backward compatibility, but new preprocessing no longer creates single-file runtime artifacts.
- DuckDB is the runtime reader.
- Tile responses return HTTP 200 with `application/vnd.mapbox-vector-tile`.
- Redis cache and in-process L1 cache are enabled.
- The cache key includes `engine`, user/session scope, `asset_id`, `tile_version`, `cache_schema_version`, and `z/x/y`.
- `tile_version` is part of the URL to bust browser/CDN/Redis cache after reprocessing.
- Every layer respects its own `min_zoom` and `max_zoom`.
- The existing `cairo` asset was migrated to profile=`boundary` and `min_zoom=0` because it represents governorate/admin-boundary polygons.
- Tile access is private: the signed tile token is scoped to `user_id`, `session_id`, `asset_id`, `tile_version`, and `engine`.

Not implemented yet:

- Runtime use of simplified geometry columns such as `geom_z0_6` and `geom_z7_12`.
- Runtime loading of storage paths directly from `yosegi_hints.json`; current file selection uses AssetFile metadata.
- Distributed locking across workers. Current locking is process-local via `asyncio.Lock`.

## Data Flow

```mermaid
flowchart LR
    A["Upload vector file"] --> B["Ingest / Scout"]
    B --> C["Convert to GeoParquet data artifact"]
    C --> D["Build DuckDB tile runtime parquet"]
    D --> E["Publish data + tile_runtime + hints artifacts"]
    E --> F["get_tile_access returns DuckDB tile URL"]
    F --> G["MapLibre requests z/x/y.pbf"]
    G --> H["Backend DuckDB read_parquet + ST_AsMVT"]
    H --> I["Redis/L1 cache"]
    I --> J["MapLibre renders vector layer"]
```

## Backend Components

### Runtime Builder

File:

```text
app/services/gis/vector/yosegi_runtime.py
```

Responsibilities:

- Read the source GeoParquet.
- Ensure CRS is EPSG:4326.
- Normalize the geometry column name to `geometry`.
- Add `griidai_fid` if it does not already exist.
- Compute per-feature bounding boxes:
  - `bbox_xmin`
  - `bbox_xmax`
  - `bbox_ymin`
  - `bbox_ymax`
- Add `layer_name`.
- Compute `min_zoom` and `max_zoom` for each feature from `tile_zoom_policy`.
- Ensure pruning columns are not null.
- Sort rows to improve pruning:
  - `min_zoom`
  - `bbox_xmin`
  - `bbox_ymin`
  - `bbox_xmax`
  - `bbox_ymax`
- Write the runtime GeoParquet with ZSTD compression and configured row group size.
- Write a local hints file.

### Zoom Policy

File:

```text
app/services/gis/vector/zoom_policy.py
```

The zoom policy controls when layers and features should be visible. It is stored in `asset.metadata_.tile_zoom_policy`.

Current policies:

| Profile | Min | Low | Mid | High | Max | Use Case |
|---|---:|---:|---:|---:|---:|---|
| `boundary` | 0 | 0 | 6 | 10 | 14 | Administrative boundaries and governorates |
| `generic_vector` | 0 | 0 | 12 | 13 | 16 | Unknown vector uploads |
| `road` | 3 | 3 | 9 | 13 | 16 | Roads and transport lines |
| `poi` | 5 | 5 | 12 | 14 | 17 | Points, stations, and POIs |
| `water` | 0 | 0 | 7 | 12 | 16 | Water features |
| `landuse` | 5 | 5 | 10 | 13 | 16 | Landuse and landcover |
| `place` | 0 | 0 | 8 | 12 | 16 | Places, cities, and labels |
| `rail` | 8 | 8 | 11 | 13 | 16 | Rail networks |
| `building` | 13 | 13 | 14 | 15 | 16 | Buildings |
| `address` | 16 | 16 | 16 | 17 | 17 | Addresses and house numbers |
| `aeroway` | 9 | 9 | 12 | 14 | 16 | Airports and runways |

`boundary` detail by `admin_level`:

| admin_level | min_zoom |
|---:|---:|
| 2 | 0 |
| 3 | 3 |
| 4 | 4 |
| 5 | 6 |
| 6 | 8 |
| 7 | 10 |
| 8 | 11 |
| 9 | 12 |
| 10 | 13 |

Aliases that map to `boundary`:

```text
divisions, division, division_area, division_boundary,
admin, administrative, admin_boundary,
governorate, governorates,
boundary, boundaries
```

### Tile Renderer

File:

```text
app/services/gis/duckdb_tiles.py
```

Responsibilities:

- Build the tile cache key.
- Read from L1/Redis cache when available.
- Use one `asyncio.Lock` per tile key to reduce in-process cache stampede.
- Resolve the runtime parquet path to:
  - `gs://...` when GCS HMAC credentials are configured.
  - Signed HTTPS URL when HMAC credentials are not configured.
- Compute tile bounds in:
  - EPSG:4326 for scalar filtering.
  - EPSG:3857 for the MVT envelope.
- Generate the DuckDB SQL.
- Transform geometry from EPSG:4326 to EPSG:3857.
- Generate the MVT using DuckDB spatial functions.
- Emit structured logs such as:
  - `duckdb_tile_rendered`
  - `duckdb_query_time_ms`
  - `tile_size_bytes`
  - `duckdb_tile_cache_hit`
  - `duckdb_tile_attribute_projection_adjusted`

Current SQL shape:

```sql
WITH tile_features AS (
    SELECT
        ST_AsMVTGeom(
            ST_Transform("geometry", 'EPSG:4326', 'EPSG:3857'),
            ST_MakeBox2D(
                ST_Point($tile_xmin_3857, $tile_ymin_3857),
                ST_Point($tile_xmax_3857, $tile_ymax_3857)
            ),
            4096,
            $dynamic_buffer,
            true
        ) AS geom,
        griidai_fid,
        $attribute_projections
    FROM read_parquet($runtime_parquet_url)
    WHERE min_zoom <= $z
      AND max_zoom >= $z
      AND bbox_xmin <= $tile_xmax_4326
      AND bbox_xmax >= $tile_xmin_4326
      AND bbox_ymin <= $tile_ymax_4326
      AND bbox_ymax >= $tile_ymin_4326
)
SELECT ST_AsMVT(tile_features, $layer_name)
FROM tile_features
WHERE geom IS NOT NULL;
```

### Tile Endpoint

File:

```text
app/api/v1/tiles.py
```

Endpoint:

```text
/api/v1/tiles/duckdb/{asset_id}/{tile_version}/{z}/{x}/{y}.pbf
```

Responsibilities:

- Validate the tile JWT.
- Validate that the JWT `user_id` and `session_id` match the requested asset.
- Ensure the active engine is DuckDB.
- Ensure the runtime is ready.
- Ensure the `tile_version` in the URL matches asset metadata.
- Call `render_duckdb_tile`.
- Return PBF with headers:
  - `Content-Type: application/vnd.mapbox-vector-tile`
  - `X-Tile-Engine: duckdb`
  - `X-Tile-Version`
  - `Cache-Control: private`

### Tile Access

File:

```text
app/api/v1/visualizations.py
```

Endpoint:

```text
/api/v1/visualizations/tiles/access?type=duckdb&asset_id=...
```

Responsibilities:

- Ensure the asset exists in the requested session.
- Ensure the DuckDB runtime is ready.
- Create a signed tile JWT.
- Build a versioned URL:

```text
/api/v1/tiles/duckdb/{asset_id}/{tile_version}/{z}/{x}/{y}.pbf?api_key=...
```

- Return metadata to the Frontend:
  - `layer_name`
  - `tile_source_layer`
  - `minzoom`
  - `maxzoom`
  - `bounds_wgs84`
  - `geometry_types`
  - `tile_runtime`

## Frontend Components

### Tile Source Hook

File:

```text
GriidAi-Frontend/src/hooks/useVectorTileSource.ts
```

Responsibilities:

- Request tile access from the Backend.
- Read returned metadata.
- Resolve the MapLibre source layer name.
- Resolve `minzoom` and `maxzoom`.
- Store vector layer metadata in Redux.
- Return the tile URL template to MapLibre.

### Vector Layer

File:

```text
GriidAi-Frontend/src/pages/Session/MainPanel/MapSection/Layers/VectorLayers/VectorLayer.tsx
```

Responsibilities:

- Create the MapLibre vector source.
- Pass:
  - `tiles`
  - `minzoom`
  - `maxzoom`
  - `bounds`
  - `promoteId`
- Create layer styling by geometry type:
  - Polygon -> fill + stroke.
  - LineString -> line.
  - Point -> circle.

## Cache Model

Cache levels:

1. In-process L1 cache.
2. Redis cache shared by Backend workers/servers.

Cache key:

```text
vtile:{engine}:{user/session scope}:{asset_id}:{tile_version}:{cache_schema_version}:{style_hash}:{z}:{x}:{y}
```

Notes:

- Redis is shared for performance, not for authorization. A cached private tile is only returned after the signed tile token passes asset/user/session validation.
- Browser-facing tile responses use `Cache-Control: private`, not `public`, because user-uploaded assets are private.
- `tile_version` busts cache after reprocessing.
- `cache_schema_version` busts cache after SQL/schema/cache behavior changes.
- Old DuckDB tile cache was cleared after the zoom-filter logic was corrected because some tiles were generated with a temporary workaround.

## Empty Tiles

The endpoint returns HTTP 200 for successful tile requests. If no features intersect the tile, DuckDB returns an empty or near-empty MVT. This is preferred over HTTP 204 because MapLibre handles HTTP 200 tile responses more reliably.

## Attribute Projection

System columns are excluded from MVT attributes:

```text
geometry, geom_z0_6, geom_z7_12,
griidai_fid,
min_zoom, max_zoom,
layer_name,
bbox, geometry_bbox,
bbox_*
```

If `attributes_whitelist` exists, it is used. Otherwise, non-system columns are selected.

Unsupported DuckDB MVT property types are cast to safe VARCHAR values. One real example:

```text
Info: NULL -> cast_null_to_varchar
```

This is logged as:

```text
duckdb_tile_attribute_projection_adjusted
```

## Projection Model

Storage CRS:

```text
EPSG:4326
```

MapLibre / tile envelope CRS:

```text
EPSG:3857
```

At request time:

- The bbox filter uses WGS84/EPSG:4326.
- The MVT geometry uses Web Mercator/EPSG:3857.
- DuckDB runs:

```sql
ST_Transform("geometry", 'EPSG:4326', 'EPSG:3857')
```

## Current Limitations

1. Simplified geometry columns are not selected at runtime yet.
2. `asyncio.Lock` is process-local, not distributed.
3. Zoom-band partitioning currently writes one part per band.
4. The renderer selects partition files from AssetFile metadata, not directly from GCS paths embedded in `yosegi_hints.json`.
5. Some old assets may need migration or reprocessing if their stored metadata is inaccurate.
6. `generic_vector` starts at z0 for discoverability, but inference should be improved for large or unknown layers.

## Planned Next Steps

### Phase A: Better Classification

Improve uploaded-layer inference using:

- File name.
- Column names.
- Geometry type.
- Metadata hints.
- Manual override such as `tile_profile=boundary`.

### Phase B: Physical Partitioning

For large files, write the runtime as multiple files:

```text
zoom_band=low/part_0000.parquet
zoom_band=mid/part_0000.parquet
zoom_band=high/part_0000.parquet
```

Then store explicit paths in `yosegi_hints.json` without using wildcards.

### Phase C: Simplified Geometry Columns

Add:

```text
geom_z0_6
geom_z7_12
geometry
```

Then choose the geometry column by zoom:

```sql
CASE
    WHEN z <= 6 THEN COALESCE(geom_z0_6, geometry)
    WHEN z <= 12 THEN COALESCE(geom_z7_12, geometry)
    ELSE geometry
END
```

### Phase D: Observability

Add more structured logs and metrics:

- Empty tile reason.
- Candidate feature count before and after bbox filtering.
- Estimated row groups skipped.
- Cache status: `hit_l1`, `hit_redis`, `miss`, `lock_timeout`.
- Signed URL latency.

## Verification Checklist

Before considering a change production-ready:

- `GET /health` reports `vector_tiles.engine=duckdb` and spatial functions are available.
- A new vector upload produces:
  - data artifact.
  - tile_runtime artifact.
  - hints artifact.
- `get_tile_access` returns a URL containing `tile_version`.
- A direct tile request returns HTTP 200.
- Layers respect `minzoom` and `maxzoom`.
- `boundary` layers appear at low zoom.
- `road` layers do not appear before their minimum zoom.
- Empty tiles do not break MapLibre.
- Logs clearly explain unsupported attribute type handling.

## Important Files

Backend:

```text
app/services/gis/vector/yosegi_runtime.py
app/services/gis/vector/zoom_policy.py
app/services/gis/duckdb_tiles.py
app/services/gis/tile_runtime.py
app/api/v1/tiles.py
app/api/v1/visualizations.py
app/api/v1/files.py
app/core/config.py
```

Frontend:

```text
src/hooks/useVectorTileSource.ts
src/pages/Session/MainPanel/MapSection/Layers/VectorLayers/VectorLayer.tsx
```

## Operational Notes

- Do not change the Docker base image from:

```text
python:3.13.2-slim
```

- When changing SQL, projection, or cache behavior, update `VECTOR_TILE_CACHE_SCHEMA_VERSION` or clear Redis DuckDB tile cache.
- When changing only the policy, new assets will use it automatically. Existing assets may need migration or reprocessing because `min_zoom` and `max_zoom` are stored inside the runtime parquet.
