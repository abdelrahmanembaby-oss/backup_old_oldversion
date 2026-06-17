# LLM-Driven Vector Edit Layer Plan

## Goal

The goal of this plan is to make every user-requested vector table edit, whether it comes from the chat interface or the table UI, apply through a lightweight Edit/Delta Layer instead of rewriting the original GeoParquet data.

Old risky flow:

```text
LLM request
-> run_python
-> create replacement GeoParquet
-> publish it as an updated asset
-> tile_runtime may be lost or repaired later
```

Target flow:

```text
LLM request
-> run_python / backend tool
-> write a small edit/delta record
-> DuckDB reads base data + edit layer
-> table, map, and analysis all see the edited view
```

The LLM remains the main user interface for edits. The change is that the LLM must apply simple edits through the Edit/Delta Layer instead of rewriting the base vector dataset.

---

## Current Code Audit

The current backend already has a useful foundation:

- `app/services/gis/vector/edit_layer.py`
  - Contains helpers for schema and row edits such as rename, add, hide, update, and delete.

- `app/services/gis/vector/delta_layer.py`
  - Contains SQL builders for combining base data with schema overlays and row overlays.

- `app/services/gis/duckdb_tiles.py`
  - Contains hooks for applying delta overlays while generating MVT tiles.

- `app/services/duckdb_service.py`
  - Contains partial support for schema projection and delta overlays in DuckDB reads.

- `app/api/v1/files.py`
  - Contains edit endpoints such as:
    - `/files/edits/rename-column`
    - `/files/edits/add-column`
    - `/files/edits/hide-column`
    - row update/delete endpoints or nearby integration points.

- `app/services/assets/manifest.py`
  - Preserves important vector tile context such as `tile_runtime`, `tile_zoom_policy`, `delta_layer`, `tile_version`, and `schema_version`.

The main issue is not that the Edit Layer is missing. The issue is that it is not yet enforced as the canonical path for all simple LLM-driven vector edits.

---

## Core Problem

The LLM can currently execute edits through `run_python`.

In some cases it does the following:

1. Reads the asset.
2. Modifies a DataFrame or GeoDataFrame.
3. Writes a new Parquet/GeoParquet file.
4. Publishes it as an update to the original asset.

That is dangerous because:

- It can drop `tile_runtime`.
- It can make the layer unavailable on the map.
- It can trigger heavy rebuilds for simple changes.
- It can break zoom/runtime metadata.
- It can duplicate storage.
- It turns a lightweight operation like renaming a column into a full data rewrite.

The LLM should still be allowed to reason, plan, and run code, but for simple in-place vector edits it must call a dedicated edit API/SDK.

---

## Architectural Decision

The following operations must go through the Edit/Delta Layer:

- Rename column.
- Add column.
- Hide/delete column from the user-facing view.
- Update cells or rows.
- Delete rows.
- Insert rows/features.
- Create simple computed columns.
- Attribute-only edits.

The following operations may still create a new derived asset:

- Buffer.
- Dissolve.
- Spatial join.
- CRS transformation as a new dataset.
- Clip/export as a separate result.
- Full geometry regeneration.
- Any request where the user explicitly asks for a new file or derived layer.

---

## Data Contract

Every vector asset should have a `delta_layer` object in metadata:

```json
{
  "delta_layer": {
    "enabled": true,
    "status": "active",
    "fid_column": "griidai_fid",
    "edit_seq": 0,
    "schema_overlay": {
      "renamed_columns": {},
      "hidden_columns": [],
      "added_columns": {}
    },
    "paths": {
      "schema_overlay": null,
      "updates": [],
      "deletes": [],
      "inserts": []
    },
    "stats": {
      "schema_edit_count": 0,
      "row_update_count": 0,
      "row_delete_count": 0,
      "row_insert_count": 0,
      "delta_size_bytes": 0,
      "last_compacted_at": null
    }
  }
}
```

Important rules:

- `griidai_fid` is the stable feature key used to join edits to base features.
- Every edit increments `edit_seq`.
- Schema edits increment `schema_version`.
- Row edits increment `data_version`.
- Any edit that affects map rendering increments `tile_version`.

---

## Read Model

We need one central read model for vector data.

Instead of each feature building its own SQL, add a service such as:

```text
app/services/gis/vector/vector_read_model.py
```

Responsibilities:

1. Detect the source layout:
   - single GeoParquet.
   - canonical partitioned GeoParquet.
   - legacy runtime.

2. Read `yosegi_hints.json` if available.

3. Build the base SQL:

```sql
SELECT * FROM read_parquet([...], union_by_name=true)
```

4. Apply row overlays:
   - deletes.
   - updates.
   - inserts.

5. Apply schema overlays:
   - renamed columns.
   - added columns.
   - hidden columns.

6. Return:
   - SQL text.
   - query parameters.
   - effective schema.
   - effective column list.
   - active versions.
   - diagnostics.

Every vector read path should use this model:

- table preview.
- table pagination.
- AI analysis.
- DuckDB tile generation.
- export.
- selection/query tools.

---

## LLM / run_python Integration

The LLM can continue to use `run_python`.

However, the execution environment should expose a clear edit SDK:

```python
sdk.storage.edit_layer.rename_column(asset_id, "NAME", "embaby")
sdk.storage.edit_layer.add_column(asset_id, "score", "DOUBLE", default=0)
sdk.storage.edit_layer.hide_column(asset_id, "old_column")
sdk.storage.edit_layer.update_rows(asset_id, fids=[1, 2, 3], values={"status": "done"})
sdk.storage.edit_layer.delete_rows(asset_id, fids=[10, 11])
sdk.storage.edit_layer.insert_rows(asset_id, rows=[...])
```

The SDK should call backend services in `edit_layer.py`. It must not write or publish replacement GeoParquet files for simple edits.

---

## Prompt Policy

The analyst/tool prompts must explicitly instruct the LLM:

1. For in-place vector edits, use `sdk.storage.edit_layer`.
2. Do not create replacement Parquet for simple edits.
3. Do not modify the base GeoParquet directly.
4. For rename/add/delete/update requests, record an edit operation.
5. Only create a new artifact when the user asks for a derived dataset or the operation is truly a derived transformation.
6. After a successful edit, explain that the change was recorded in the Edit Layer.
7. If an operation is unsupported, explain why and suggest a supported alternative.

---

## Safety Guardrails

Even if the LLM tries the old path, the backend should prevent unsafe updates.

Add a guard in the artifact publish/update path:

- If a generated artifact attempts to replace the same vector asset.
- And the row count is approximately the same.
- And geometry is unchanged.
- And the change looks like a schema/attribute edit.

Then:

- Reject the replacement publish.
- Return an internal tool-facing message:

```text
Use sdk.storage.edit_layer for in-place vector edits.
Do not publish a replacement GeoParquet for simple table edits.
```

This prevents repeated cases where a layer gets edited but loses map readiness.

---

## Versioning and Cache

Every edit must apply the correct version bumps:

| Edit type | schema_version | data_version | tile_version |
|---|---:|---:|---:|
| Rename column | yes | no | yes if exposed in MVT attributes |
| Add column | yes | yes if values are materialized | yes if exposed |
| Hide column | yes | no | yes if exposed |
| Update attributes | no | yes | yes |
| Update geometry | no | yes | yes |
| Delete rows | no | yes | yes |
| Insert rows | yes if new fields are introduced | yes | yes |
| Compaction | no unless schema changes | yes | yes |

Tile URLs already include `tile_version`, so MapLibre can refresh automatically when the version changes.

Tile cache keys must include:

```text
user_id
asset_id
tile_version
z/x/y
style/layer options if needed
```

---

## Phase Plan

## Phase 0 - Stabilize Current State

Goal:

Make sure the current system stays compatible with old and new assets before enforcing the edit layer everywhere.

Tasks:

- Verify `VECTOR_DELTA_LAYER_ENABLED`.
- Verify new assets get `delta_layer` metadata.
- Verify old assets without `delta_layer` are repaired safely.
- Verify `tile_runtime` is preserved after metadata updates.
- Add startup logs for vector edit layer configuration.

---

## Phase 1 - Canonical Edit Layer Contract

Goal:

Standardize the shape of `delta_layer` metadata and sidecar files.

Tasks:

- Define canonical metadata schema.
- Add helper to initialize missing delta metadata.
- Add helper to validate delta metadata.
- Add edit operation audit fields.
- Add strict `griidai_fid` requirement.
- Add version bump helper.

---

## Phase 2 - Central Vector Read Model

Goal:

Make every vector data read go through one code path.

Tasks:

- Create `vector_read_model.py`.
- Support single GeoParquet.
- Support partitioned GeoParquet.
- Support hints.
- Apply row overlay.
- Apply schema overlay.
- Return effective schema.
- Replace duplicated read SQL in table preview.
- Replace duplicated read SQL in tile runtime.
- Replace duplicated read SQL in analysis paths.

---

## Phase 3 - Edit Layer SDK for LLM

Goal:

Give the LLM a clean API for edits.

Tasks:

- Add `sdk.storage.edit_layer`.
- Add rename column method.
- Add add column method.
- Add hide column method.
- Add update rows method.
- Add delete rows method.
- Add insert rows method.
- Return structured results.
- Return user-readable messages.
- Add SDK examples in prompts/docs.

---

## Phase 4 - Agent Prompt and Tool Policy

Goal:

Teach the LLM when to use the edit layer and when to create a new asset.

Tasks:

- Update analyst prompts.
- Update tool generation prompts.
- Add explicit "do not rewrite base data" rule.
- Add examples for rename/add/update/delete.
- Add examples for derived dataset operations.
- Add failure recovery instructions.

---

## Phase 5 - Publish Guardrail

Goal:

Prevent unsafe replacement artifacts from breaking vector assets.

Tasks:

- Detect replacement GeoParquet targeting an existing vector asset.
- Detect trivial schema/attribute edits.
- Reject unsafe replacement.
- Tell the agent to use the edit layer.
- Log the guardrail decision.
- Allow override only for explicit derived asset requests.

---

## Phase 6 - Frontend Table and AI Integration

Goal:

Make the user experience clear and reliable.

Tasks:

- Keep the Ask AI table chat.
- Make table chat use the normal LLM flow.
- Refresh table after edit success.
- Refresh map source after tile version bump.
- Show edit status in metadata panel.
- Display `tile_runtime` as readable data.
- Display `tile_zoom_policy` as readable data.
- Hide system columns by default.
- Add advanced toggle for system columns.

---

## Phase 7 - Tile Runtime Integration

Goal:

Make the map read base data plus active edits.

Tasks:

- Ensure tile SQL uses the central read model or the same delta builder.
- Ensure schema rename affects MVT attributes.
- Ensure row update affects MVT properties.
- Ensure geometry update affects bbox/tile visibility.
- Ensure delete hides a feature from tiles.
- Ensure insert appears on the map.
- Ensure `tile_version` bump refreshes MapLibre.
- Add logs with edit layer state per tile request.

---

## Phase 8 - Mandatory Delta Compaction

This is a required phase, not a later optional optimization.

Goal:

Prevent the edit layer from growing forever and preserve DuckDB performance and storage efficiency.

Compaction means:

```text
base parts + active edits
-> materialize a clean effective GeoParquet
-> run the same DuckDB/Yosegi runtime builder used by upload
-> publish new clean data/runtime/hints/index artifacts
-> archive/clear applied edits
-> bump versions
```

Compaction triggers:

- Manual trigger from endpoint/admin.
- Automatic trigger when:
  - edit count exceeds threshold.
  - delta size exceeds a percentage of base size.
  - tile/query latency exceeds a threshold.
  - sidecar file count becomes too large.

Tasks:

- Build compaction planner.
- Identify affected parts from `griidai_fid` and bbox.
- Read affected parts only.
- Apply updates/deletes/inserts.
- Rebuild the clean runtime through `build_duckdb_tile_runtime`.
- Preserve the same `asset_id`.
- Preserve stable `griidai_fid` values.
- Let the runtime builder decide single runtime vs canonical partitioned GeoParquet.
- Publish canonical partitioned parts as active `data` files when selected.
- Publish runtime parts, hints, and row-group index when selected.
- Purge stale runtime artifacts only after the new artifacts upload successfully.
- Rewrite only affected parts in a later performance optimization.
- Validate row counts.
- Validate unique `griidai_fid`.
- Update hints.
- Update row-group index if used.
- Archive compacted edits.
- Reset active delta layer.
- Bump `data_version`.
- Bump `tile_version`.
- Add detailed logs.

---

## Phase 9 - Tests and Validation

Goal:

Validate the whole flow end-to-end.

Tests:

- Rename column through LLM.
- Add column through LLM.
- Hide column through LLM.
- Update one row.
- Update many rows.
- Delete rows.
- Insert rows.
- Table sees edits.
- Map sees edits.
- Analysis sees edits.
- Export sees edits.
- No replacement GeoParquet is published for simple edits.
- Tile runtime remains ready.
- `tile_version` increments.
- Compaction merges edits correctly.
- Old assets remain compatible.

---

## Success Criteria

The implementation is successful when:

- The user asks the AI to edit a vector table.
- The LLM executes the edit without creating a replacement GeoParquet.
- The edit appears in the table.
- The edit appears on the map when relevant.
- The layer remains `ready`.
- `tile_runtime` is not lost.
- `tile_version` is updated.
- Compaction can merge edits back into the base data without a full rebuild.
