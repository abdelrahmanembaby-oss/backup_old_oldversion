# Large Vector Performance Validation

This checklist is the operational guide for validating large vector uploads after
the DuckDB/GCS performance work.

## Goal

Large vector assets should finish reliably without increasing storage cost or
breaking the DuckDB tile runtime. The validation must separate:

- browser upload time,
- backend local acquisition time,
- vector preprocessing time,
- DuckDB/Yosegi runtime build time,
- GCS artifact publish time,
- first map render time.

## Expected Log Order

### 1. Local Acquisition

Log name:

```text
preprocess_asset_phase_timing
```

Expected `phase`:

```text
local_acquisition
```

This measures getting the uploaded/source file ready inside the Celery worker.

Important fields:

- `asset_id`
- `session_id`
- `file_size_bytes`
- `elapsed_ms`

### 2. Vector Preprocessing

Log name:

```text
vector_preprocess_phase_timing
```

Expected phases:

- `discovery`
- `validation`
- `conversion`
- `metadata_and_zoom_policy`
- `duckdb_runtime_build`
- `pmtiles_build` only when PMTiles is enabled

The main phase for DuckDB readiness is:

```text
duckdb_runtime_build
```

Important fields:

- `layout`
- `partition_strategy`
- `runtime_artifact_count`
- `runtime_artifact_size_bytes`
- `explicit_path_count`
- `row_group_index_file_size_bytes`
- `elapsed_ms`

### 3. Preprocessing Total Without GCS Publish

Log name:

```text
preprocess_asset_completed_timing
```

This is the full preprocessing task time before artifact publishing.

Important fields:

- `artifact_count`
- `artifact_purposes`
- `elapsed_ms`

### 4. Artifact Publish Total

Log names:

```text
artifact_publish_phase_started
artifact_publish_phase_finished
artifact_publish_phase_failed
```

This is the high-level publish timing around the artifact upload/sync step.

Important fields:

- `mode`: `parallel_prepared` or `sequential`
- `artifact_count`
- `published_artifact_count`
- `artifact_purposes`
- `declared_size_bytes`
- `elapsed_ms`
- `error_count`

### 5. GCS Upload Details

Log names:

```text
gcs_artifact_upload_batch_started
gcs_artifact_upload_batch_finished
gcs_artifact_upload_started
gcs_artifact_upload_finished
gcs_upload_finished
gcs_upload_failed
```

These show the actual GCS publishing behavior.

Important fields:

- `mode`: `parallel_chunks`, `serial_resumable_chunks`, or `simple`
- `chunk_size_bytes`
- `max_workers`
- `worker_type`
- `size_bytes`
- `elapsed_ms`
- `upload_speed_mb_s`

## Success Criteria

For a large GeoParquet/vector upload:

- `duckdb_runtime_build` completes successfully.
- `artifact_publish_phase_finished` appears after preprocessing.
- Large uploads use `parallel_chunks` or `serial_resumable_chunks`, not tiny simple uploads.
- `gcs_upload_failed` does not appear for runtime artifacts.
- `tile_runtime.status` is `ready`.
- `tile_version` is present and increases after rebuild/compaction.
- `get_tile_access` returns a DuckDB tile URL.
- First map render triggers prewarm/cache logs and then normal tile responses.

## Current Runtime Defaults

These are the expected local Docker values after the performance update:

- `GCS_CHUNK_SIZE_BYTES=67108864`
- `GCS_SERIAL_CHUNK_SIZE_BYTES=67108864`
- `GCS_PARALLEL_UPLOAD_ENABLED=true`
- `GCS_PARALLEL_DOWNLOAD_ENABLED=true`
- `GCS_TRANSFER_WORKER_TYPE=thread`
- `GCS_MAX_WORKERS=4`
- `GCS_UPLOAD_RETRY_DEADLINE_SECONDS=7200`
- `VECTOR_TILE_PARTITION_TARGET_BYTES=134217728`
- `VECTOR_TILE_PARTITION_MAX_FEATURES_PER_FILE=250000`

## Benchmark Reference

Synthetic local benchmark after the update:

- 50k features: DuckDB runtime build around 0.8 seconds.
- 150k features: DuckDB runtime build around 1.8 seconds.
- Local tile queries: usually tens to a few hundred milliseconds depending on zoom and selected features.

This benchmark does not prove GCS performance. The final proof must come from a
real large upload and the logs listed above.
