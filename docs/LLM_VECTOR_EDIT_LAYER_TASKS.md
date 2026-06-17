# LLM-Driven Vector Edit Layer Tasks

## How To Use This File

This is the implementation checklist for connecting LLM and table edits to the Edit/Delta Layer.

Rules:

- Only mark `[x]` after the work is implemented and validated.
- Add any new bug or decision to the Notes section.
- Document any prompt, SDK, backend, frontend, or read-path change here.
- Final goal: no simple vector edit should rewrite the base GeoParquet.

---

## Current Status

| Phase | Status | Notes |
|---|---|---|
| Phase 0 - Stabilize Current State | In Progress | Config, startup log, and backend container health checked |
| Phase 1 - Canonical Edit Layer Contract | In Progress | Contract helpers exist; edit audit and full legacy repair still pending |
| Phase 2 - Central Vector Read Model | In Progress | Effective read support exists in DuckDB/table/tile paths; dedicated module still pending |
| Phase 3 - Edit Layer SDK for LLM | In Progress | SDK namespace added for rename/add/hide/update/delete/insert |
| Phase 4 - Agent Prompt and Tool Policy | In Progress | Analyst/tool-generation prompts now route lightweight edits to edit layer |
| Phase 5 - Publish Guardrail | In Progress | SDK publish guard blocks replacement vector updates when a runtime asset record exists |
| Phase 6 - Frontend Table and AI Integration | In Progress | Floating Ask AI routes to LLM with asset context; live browser validation pending |
| Phase 7 - Tile Runtime Integration | In Progress | MVT SQL applies delta/schema overlay; live MapLibre validation still pending |
| Phase 8 - Mandatory Delta Compaction | In Progress | Compaction now rebuilds DuckDB/Yosegi runtime through the same builder used by upload; affected-part-only compaction still pending |
| Phase 9 - Tests and Validation | In Progress | Compile validation and Docker delta-layer tests pass; live E2E still pending |

---

## Phase 0 - Stabilize Current State

- [x] Verify `VECTOR_DELTA_LAYER_ENABLED` from config.
- [x] Add startup log showing whether the delta layer is enabled.
- [ ] Verify new vector assets receive `delta_layer` metadata.
- [x] Add safe metadata repair for old assets missing `delta_layer`.
- [x] Verify repair preserves `tile_runtime`.
- [x] Verify repair preserves `tile_zoom_policy`.
- [x] Verify repair preserves `tile_version`.
- [ ] Verify repair preserves `schema_version`.
- [x] Add log when metadata repair runs.
- [ ] Add log when an asset has no edit layer but remains readable.

### Validation

- [x] Existing asset without delta layer still opens.
- [ ] Existing asset with tile runtime still renders.
- [ ] New upload has active delta metadata.
- [ ] No accidental asset status regression.
- [x] Backend stack starts after rebuild.
- [x] `/health` reports `vector_tiles.status=healthy`.
- [x] DuckDB startup self-test finds `ST_AsMVT` and `ST_AsMVTGeom`.

---

## Phase 1 - Canonical Edit Layer Contract

- [x] Define canonical `delta_layer` metadata shape.
- [x] Add `empty_delta_layer_metadata()` compatibility checks.
- [x] Add `validate_delta_layer_metadata()`.
- [x] Add `ensure_delta_layer_metadata(asset)`.
- [x] Add `normalize_delta_layer_metadata(delta_layer)`.
- [x] Add `edit_seq` increment helper.
- [x] Add `schema_version` bump helper.
- [x] Add `data_version` bump helper.
- [x] Add `tile_version` bump helper.
- [ ] Add edit audit metadata.
- [ ] Add operation type enum:
  - [x] `rename_column`
  - [x] `add_column`
  - [x] `hide_column`
  - [x] `update_rows`
  - [x] `delete_rows`
  - [x] `insert_rows`
  - [x] `compaction`
- [ ] Require `griidai_fid` for row-level edits.
- [ ] Add clear error if `griidai_fid` is missing.

### Validation

- [ ] Invalid metadata is detected.
- [x] Missing metadata is normalized for read/write paths.
- [x] Versions bump correctly by edit type.
- [ ] Edit audit can explain what happened.

---

## Phase 2 - Central Vector Read Model

- [ ] Create `app/services/gis/vector/vector_read_model.py`.
- [ ] Add `resolve_vector_base_sql(asset, purpose)`.
- [x] Add support for single GeoParquet.
- [x] Add support for canonical partitioned GeoParquet.
- [x] Add support for explicit parquet path lists.
- [x] Add support for local paths.
- [x] Add support for GCS paths.
- [x] Add `read_parquet([...], union_by_name=true)` generation.
- [x] Apply delete overlay.
- [x] Apply update overlay.
- [x] Apply insert overlay.
- [x] Apply schema rename overlay.
- [x] Apply added column overlay.
- [x] Apply hidden column overlay.
- [x] Return effective schema.
- [x] Return effective column list.
- [ ] Return diagnostics:
  - [ ] base path count.
  - [ ] delta paths.
  - [ ] schema overlay status.
  - [ ] row overlay status.
  - [ ] versions.
- [x] Replace table preview SQL with read model.
- [x] Replace table pagination SQL with read model.
- [x] Replace row selection SQL with read model.
- [x] Recompute table pagination totals from effective SQL when delta inserts/deletes change row count.
- [ ] Replace analysis SQL with read model where applicable.
- [ ] Reuse read model in tile runtime or centralize equivalent behavior.

### Validation

- [ ] Table preview returns original columns when there are no edits.
- [ ] Table preview returns renamed columns after a schema edit.
- [ ] Runtime/system columns are hidden by default.
- [ ] DuckDB SQL works with one file.
- [ ] DuckDB SQL works with multiple parts.
- [ ] DuckDB SQL works after update/delete/insert overlays.
- [x] DuckDB service projection returns the effective table after schema and row overlays.
- [x] Table row API detects delta inserts/deletes that require effective row counts.

---

## Phase 3 - Edit Layer SDK for LLM

- [x] Locate the current SDK exposed to `run_python`.
- [x] Add `sdk.storage.edit_layer` namespace.
- [x] Implement `rename_column(asset_id, old_name, new_name)`.
- [x] Implement `add_column(asset_id, name, column_type, default=None)`.
- [x] Implement `hide_column(asset_id, name)`.
- [x] Implement `update_rows(asset_id, fids, values)`.
- [x] Implement `delete_rows(asset_id, fids)`.
- [x] Implement `insert_rows(asset_id, rows)`.
- [x] Implement `describe_edits(asset_id)`.
- [x] Implement `preview_effective_table(asset_id, limit=...)`.
- [x] Return structured result:

```json
{
  "ok": true,
  "operation": "rename_column",
  "asset_id": "...",
  "schema_version": 2,
  "tile_version": 3,
  "message": "Column NAME renamed to embaby through edit layer"
}
```

- [x] Add SDK errors with actionable messages.
- [x] Add SDK examples for the LLM prompt.

### Validation

- [x] SDK edit layer resolves dispatcher-provided runtime aliases.
- [x] SDK edit layer resolves UUID/alias handles without requiring DB proxy lookup first.
- [x] Generated tool runner can call SDK rename.
- [x] Generated tool runner can call SDK add column.
- [x] Generated tool runner can call SDK row update.
- [x] Generated tool runner can call SDK hide column.
- [x] Generated tool runner can call SDK row delete.
- [x] Generated tool runner can call SDK row insert.
- [x] SDK calls do not create replacement GeoParquet.
- [ ] SDK calls update asset metadata safely.

---

## Phase 4 - Agent Prompt and Tool Policy

- [x] Find analyst/system prompt files.
- [x] Add rule: simple in-place vector edits must use `sdk.storage.edit_layer`.
- [x] Add rule: do not write replacement Parquet for simple edits.
- [x] Add rule: only create a new artifact for derived datasets.
- [ ] Add examples:
  - [x] rename column.
  - [x] add column.
  - [x] hide column.
  - [x] update selected rows.
  - [x] delete selected rows.
  - [ ] calculate new column.
- [ ] Add examples for when to create a new asset.
- [x] Add failure recovery instruction.
- [x] Add user-facing response template after edit success.
- [x] Add user-facing response template after unsupported edit.

### Validation

- [ ] LLM chooses edit SDK for rename.
- [ ] LLM chooses edit SDK for add column.
- [ ] LLM chooses edit SDK for row update.
- [ ] LLM does not publish replacement Parquet for simple edits.

---

## Phase 5 - Publish Guardrail

- [x] Locate artifact publish path.
- [x] Detect replacement update targeting an existing vector asset.
- [ ] Detect same-row-count schema-only artifact.
- [ ] Detect attribute-only update artifact.
- [ ] Detect geometry unchanged replacement.
- [x] Reject unsafe replacement for simple edits.
- [x] Return internal error message instructing edit layer usage.
- [x] Allow explicit derived asset creation.
- [x] Log guardrail decisions.
- [ ] Add config flag for guardrail strictness.

### Validation

- [ ] Unsafe rename-by-replacement is blocked.
- [ ] Legitimate derived dataset is allowed.
- [ ] User receives a useful AI message.
- [ ] Asset remains ready after blocked publish.

---

## Phase 6 - Frontend Table and AI Integration

- [x] Keep Ask AI floating panel in the table.
- [x] Ensure table AI sends correct asset/session context.
- [x] Ensure table AI sends the open table `asset_id` inside the LLM-visible prompt.
- [x] Ensure table AI chat text goes to the LLM instead of a local rename parser.
- [x] Preserve table AI message metadata across tool calls so final AI responses stay in the table chat.
- [x] Ensure table AI does not duplicate messages in the main chat unless intended.
- [x] Invalidate table rows after stream completion so LLM edits can refresh the open table.
- [x] Invalidate selected asset/catalog metadata after stream completion.
- [x] Invalidate vector tile source queries after stream completion so `tile_version` changes can refresh MapLibre sources.
- [x] Show edit status in metadata panel.
- [x] Show readable `tile_runtime`.
- [x] Show readable `tile_zoom_policy`.
- [x] Hide system columns by default.
- [ ] Add advanced toggle to show system columns.
- [x] Show user columns first.
- [ ] Preserve pagination state where possible.

### Validation

- [ ] Ask AI opens inside the table.
- [ ] AI rename is reflected in the table header.
- [ ] AI edit does not break layer visibility.
- [ ] Map refreshes after edit.
- [x] No `[object Object]` appears in the metadata panel.
- [x] Frontend production build passes after Table AI wiring changes.
- [x] Frontend production build passes after stream metadata/refresh changes.

---

## Phase 7 - Tile Runtime Integration

- [x] Ensure MVT SQL applies row deletes.
- [x] Ensure MVT SQL applies row updates.
- [x] Ensure MVT SQL applies row inserts.
- [x] Ensure MVT SQL applies schema rename for attributes.
- [x] Ensure hidden columns are excluded from MVT attributes.
- [x] Ensure added columns can appear in MVT attributes if allowed.
- [ ] Ensure geometry update recalculates tile visibility.
- [ ] Ensure bbox filters include edit overlays safely.
- [x] Ensure tile cache key includes `tile_version`.
- [ ] Ensure MapLibre source URL changes after edit.
- [ ] Add tile logs:
  - [ ] asset id.
  - [ ] tile version.
  - [ ] schema version.
  - [ ] delta edit seq.
  - [ ] selected parts.
  - [ ] delta paths.

### Validation

- [ ] Rename appears in MVT attributes.
- [ ] Attribute update appears on map/query.
- [ ] Deleted feature disappears from map.
- [ ] Inserted feature appears on map.
- [ ] Tile remains HTTP 200 for empty tiles.

---

## Phase 8 - Mandatory Delta Compaction

This is a required implementation phase, not a later optimization.

- [x] Design compaction metadata contract.
- [x] Add compaction thresholds:
  - [x] max edit count.
  - [x] max delta size ratio.
  - [x] max sidecar file count.
  - [ ] max query/tile latency trigger.
- [x] Add manual compaction endpoint.
- [x] Add SDK compaction method (`storage.edit_layer.compact`).
- [x] Add optional auto-compaction trigger after successful edit commit (`VECTOR_DELTA_AUTO_COMPACT_ENABLED`).
- [x] Add background compaction worker trigger (`compact_vector_delta_layer_task`).
- [ ] Add periodic scanner for assets already above compaction thresholds.
- [ ] Identify affected parts from edits.
- [ ] Identify affected parts from bbox for geometry edits.
- [ ] Read affected parts only.
- [x] Apply active schema overlay.
- [x] Apply row updates.
- [x] Apply row deletes.
- [x] Apply row inserts.
- [x] Rewrite current effective view to temp runtime file.
- [x] Rebuild DuckDB/Yosegi runtime from the compacted effective GeoParquet.
- [x] Preserve the same `asset_id` during compaction.
- [x] Preserve existing `griidai_fid` values during compaction.
- [x] Let the runtime builder decide single-file vs canonical partitioned layout after compaction.
- [x] Publish canonical partitioned runtime parts as active `data` files when that layout is selected.
- [x] Publish legacy zoom-pyramid runtime parts as active `tile_runtime` files when that layout is selected.
- [x] Keep single-runtime assets as one active `data` file when thresholds select single runtime.
- [x] Validate temp runtime file.
- [x] Validate feature count.
- [x] Validate unique `griidai_fid`.
- [x] Validate required runtime columns.
- [x] Update `yosegi_hints.json`.
- [x] Update row-group index if present.
- [x] Atomically publish new runtime artifacts after validation/upload plan succeeds.
- [x] Purge stale runtime hints/index records only after the new artifacts are uploaded.
- [x] Archive compacted edit sidecars in metadata.
- [x] Reset active delta layer metadata.
- [x] Bump `data_version`.
- [x] Bump `tile_version`.
- [x] Add detailed compaction logs.
- [x] Add compaction failure rollback by keeping DB unchanged until upload/validation succeeds.
- [x] Return compaction threshold and auto-compaction outcome in edit API responses.

### Validation

- [ ] Compaction does not lose rows.
- [ ] Compaction does not duplicate `griidai_fid`.
- [ ] Compacted table equals base plus edits.
- [ ] Compacted map equals base plus edits.
- [ ] Old edit sidecars no longer apply after archive.
- [ ] Tile cache invalidates after compaction.
- [x] Failed compaction keeps the old asset working.
- [x] Unit upload-plan test confirms canonical partitioned compaction publishes data parts plus hints/index.
- [x] Unit upload-plan test confirms single-runtime compaction publishes one data file plus hints.

---

## Phase 9 - Tests and Validation

- [x] Unit test for schema overlay rename.
- [x] Unit test for schema overlay add.
- [x] Unit test for chained schema rename preserving physical source mapping.
- [x] Unit test for schema overlay hide.
- [x] Unit test for row update overlay.
- [x] Unit test for row delete overlay.
- [x] Unit test for row insert overlay.
- [x] Unit test for latest edit wins.
- [ ] Unit test for vector read model SQL.
- [x] Unit test for delta overlay SQL generation.
- [x] Unit test for SDK edit-layer alias resolution in runtime context.
- [x] Unit test for generated tool runner calling `storage.edit_layer.rename_column`.
- [x] Unit test for generated tool runner calling add/hide/update/delete/insert edit SDK methods.
- [x] Unit test for DuckDB service effective read view after rename/add/hide/update/delete/insert overlays.
- [x] Unit test for table row count invalidation after insert/delete delta paths.
- [ ] Unit test for version bump helper.
- [ ] API test for rename endpoint.
- [ ] API test for add column endpoint.
- [ ] API test for hide column endpoint.
- [ ] API test for update rows endpoint.
- [ ] API test for delete rows endpoint.
- [ ] API test for insert rows endpoint.
- [ ] LLM/run_python smoke test for rename.
- [ ] LLM/run_python smoke test for row update.
- [ ] Frontend smoke test for table AI edit.
- [ ] MapLibre smoke test after edit.
- [ ] Compaction E2E test.
- [x] Unit test for compaction upload plan in canonical partitioned layout.
- [x] Unit test for compaction upload plan in single-runtime layout.
- [ ] Legacy asset compatibility test.
- [x] Python compile validation for touched backend files.
- [x] Python compile validation for `tests/test_delta_layer.py`.
- [x] Direct Python execution of `tests/test_delta_layer.py` passes.
- [x] Direct Docker execution of `tests/test_delta_layer.py` passes in the FastAPI container.
- [x] Backend Docker dev stack rebuild/start succeeds.
- [x] FastAPI health endpoint returns healthy after rebuild.

### Final Acceptance

- [ ] User can ask AI to rename a column.
- [ ] User can ask AI to add a column.
- [ ] User can ask AI to update rows.
- [ ] User can ask AI to delete rows.
- [ ] Table shows the edited view.
- [ ] Map shows the edited view.
- [ ] Analysis uses the edited view.
- [ ] Base GeoParquet is not rewritten for simple edits.
- [ ] `tile_runtime` remains ready.
- [ ] Compaction can merge edits safely.

---

## Notes

- The LLM remains the main interface.
- `run_python` remains allowed.
- The change is not to remove LLM power, but to give it the correct edit API.
- Simple edits must be overlay edits.
- Heavy derived operations may still create new assets.
- `pytest` is not installed in the current host Python environments, but the new delta-layer test module runs successfully through direct Python execution.
- `storage.edit_layer` now resolves dispatcher-provided `asset_aliases` before falling back to DB lookup, which makes LLM/runtime alias handles less fragile.
- `storage.edit_layer` now returns immediately for UUID handles after alias resolution; the edit service still performs the authoritative DB/session/user validation.
- Table AI streaming error messages now preserve `table_chat_id` metadata, so edit failures stay in the floating table chat instead of leaking into the main chat.
- Delta compaction now materializes the effective table, runs the same DuckDB/Yosegi runtime builder used by upload, uploads the generated data/runtime/hints/index artifacts, then switches DB records only after upload succeeds.
- Current compaction rewrites the full effective runtime; affected-part-only compaction remains pending for a later performance pass.
