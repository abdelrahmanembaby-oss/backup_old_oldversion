# Canonical Partitioned GeoParquet + Delta Layer Tasks

## طريقة استخدام الملف

هذا الملف هو checklist التنفيذ. عند بدء التنفيذ، نعلم على كل خطوة بعد ما تخلص فعلاً.

القواعد:

- لا نعلم `[x]` إلا بعد التنفيذ والتحقق.
- أي تعديل في الكود لازم يتسجل هنا في القسم المناسب.
- أي مشكلة أو قرار جديد يتضاف في Notes.
- الأصول القديمة لازم تفضل شغالة أثناء الانتقال.

---

## Current Status

| Phase | Status | Notes |
|---|---|---|
| Phase 0 - Documentation | Done | تم إنشاء ملف الخطة وملف المهام |
| Phase 1 - Config & Flags | Done | تم إضافة flags للـ storage layout والـ delta contract |
| Phase 2 - Data Model Helpers | In Progress | تم دعم data parts وmanifest slots وhints fallback، وباقي helpers للـ edits |
| Phase 3 - Canonical Partition Writer | Done | تم إخراج full-schema parts وhints وrow-group index |
| Phase 4 - DuckDB Analysis Read Path | In Progress | تم دعم data parts وdelta overlay وschema overlay للقراءة |
| Phase 5 - DuckDB Tile Runtime Read Path | In Progress | تم دعم قراءة canonical partitioned parts وhints fallback وdelta/schema overlay |
| Phase 6 - Delta Layer | In Progress | تم إضافة contract وread overlay وخدمات schema/row edits، ولسه insert/compaction وتجربة UI فعلية |
| Phase 7 - Compaction | Pending | لم يبدأ |
| Phase 8 - Frontend/Table Polish | In Progress | تم تحسين عرض tile runtime / zoom policy، وباقي table/render polish |
| Phase 9 - Tests & Validation | In Progress | تم syntax validation وcontainer smoke tests وperformance benchmark synthetic، ولم تتم تجربة upload/render فعلية بعد |

---

## Phase 0 - Documentation

- [x] إنشاء ملف الخطة المعمارية.
- [x] إنشاء ملف tasks تفصيلي.
- [ ] مراجعة الخطة مع التيم.
- [ ] تثبيت القرارات النهائية قبل التنفيذ.

---

## Phase 1 - Config & Feature Flags

- [x] إضافة config جديد: `VECTOR_TILE_STORAGE_LAYOUT`.
- [x] إضافة config: `VECTOR_DELTA_LAYER_ENABLED`.
- [x] إضافة config: `VECTOR_DELTA_COMPACTION_MAX_EDIT_RATIO`.
- [x] إضافة config: `VECTOR_DELTA_COMPACTION_MAX_BYTES`.
- [x] تثبيت backward compatibility للـ layouts القديمة.
- [x] التأكد أن Python image تظل `python:3.13.2-slim`.
- [ ] إضافة logs عند startup توضح الـ tile engine والـ storage layout.

### Validation

- [x] تشغيل syntax validation للملفات المعدلة.
- [x] التأكد من قراءة القيم من `.env`.
- [ ] التأكد أن default layout لا يكسر assets قديمة بتجربة upload فعلية.

---

## Phase 2 - Data Model & Asset File Helpers

- [x] إضافة helper يرجع كل active data parts للـ asset.
- [x] تعديل افتراض `asset.geoparquet` كملف واحد فقط.
- [x] إضافة helper يحدد layout من metadata.
- [ ] إضافة helper يقرأ `yosegi_hints.json`.
- [ ] إضافة helper يميز بين:
  - [ ] single data file.
  - [ ] legacy tile runtime.
  - [ ] canonical partitioned data parts.
- [x] تحديث `asset_has_duckdb_tile_source()`.
- [ ] إضافة metadata keys موحدة:
  - [x] `tile_storage_layout`.
  - [x] `data_version`.
  - [x] `tile_version`.
  - [x] `hints_path`.
  - [x] `partition_strategy`.

### Validation

- [ ] asset صغير قديم يظل جاهز للعرض.
- [ ] asset legacy runtime يظل جاهز للعرض.
- [ ] asset جديد partitioned يتعرف عليه النظام بتجربة upload فعلية.

---

## Phase 3 - Canonical Partition Writer

- [x] إنشاء writer جديد لـ `canonical_partitioned_geoparquet`.
- [x] قراءة المصدر وتحويله لـ EPSG:4326.
- [x] ضمان وجود `griidai_fid`.
- [x] حساب bbox لكل feature.
- [x] حساب `min_zoom` و `max_zoom`.
- [x] حساب `intro_band`.
- [x] تصنيف profile:
  - [x] roads.
  - [x] buildings.
  - [x] boundaries.
  - [x] water.
  - [x] landuse.
  - [x] poi.
  - [x] generic.
- [x] تقسيم features حسب intro band.
- [x] تقسيم كل band spatially.
- [x] كتابة full-schema parts.
- [x] استخدام ZSTD level 1.
- [x] ضبط row group size.
- [x] كتابة GeoParquet metadata.
- [x] كتابة `yosegi_hints.json`.
- [x] كتابة `row_group_index.parquet`.
- [x] تسجيل كل data part في `asset_files`.
- [x] تحديث asset metadata.
- [x] عدم إنشاء thin runtime في layout الجديد.

### Validation

- [x] مجموع features في parts = المصدر.
- [x] لا يوجد duplicate في `griidai_fid`.
- [x] كل part يحتوي أعمدة اليوزر الأصلية.
- [x] كل part يحتوي أعمدة runtime.
- [x] hints paths كلها موجودة.
- [ ] size report يظهر قبل/بعد.

---

## Phase 4 - DuckDB Analysis/Table Read Path

- [x] تعديل `resolve_asset_sql()` لدعم list of data parts.
- [x] استخدام `read_parquet([...], union_by_name=true)`.
- [x] دعم local paths و GCS paths.
- [x] تطبيق insert/update/delete overlay عند تفعيل delta.
- [x] تطبيق schema overlay لاحقاً عند تفعيل delta.
- [x] إخفاء runtime columns افتراضياً في view table.
- [ ] التأكد أن أعمدة اليوزر الأصلية تظهر في الجدول.
- [ ] تحسين pagination للجدول.

### Validation

- [ ] `COUNT(*)` يعمل على partitioned asset.
- [ ] view table يعرض أعمدة الداتا الأصلية.
- [ ] runtime columns لا تظهر افتراضياً.
- [ ] query samples ترجع بسرعة مقبولة.

---

## Phase 5 - DuckDB Tile Runtime Read Path

- [x] دعم layout `canonical_partitioned_geoparquet` في tile service.
- [x] قراءة hints مباشرة كـ cached fallback.
- [x] اختيار bands cumulative حسب zoom:
  - [x] low zoom: low.
  - [x] mid zoom: low + mid.
  - [x] high zoom: low + mid + high.
- [x] إضافة `boundary_lod_pyramid` للحدود الإدارية الكبيرة:
  - [x] z0-z5 يقرأ state LOD مشتق.
  - [x] z6-z8 يقرأ county LOD مشتق.
  - [x] z9+ يقرأ detail/original data parts.
  - [x] state/county يتحفظوا كـ `tile_runtime` فقط، والـ detail يفضل `data` للتحليل والجدول.
- [x] فلترة parts حسب bbox قبل DuckDB.
- [x] تمرير explicit paths فقط.
- [x] الحفاظ على SQL projection للـ attributes whitelist.
- [x] استخدام bbox/min_zoom/max_zoom filters داخل SQL.
- [x] الحفاظ على EPSG:4326 storage و EPSG:3857 MVT output.
- [x] الحفاظ على dynamic buffer.
- [x] إرجاع empty MVT بطريقة MapLibre-compatible.
- [x] تسجيل selected parts و query time في logs.

### Validation

- [ ] Tile low zoom لا يقرأ high-only parts.
- [ ] Tile high zoom يقرأ parts المتقاطعة فقط.
- [ ] MVT يظهر في MapLibre بدون shift.
- [ ] Empty tile يرجع HTTP 200.
- [ ] log يوضح bands والـ parts المختارة.

---

## Phase 6 - Edit / Delta Layer

- [x] تصميم metadata contract للـ edits.
- [x] إضافة read overlay للـ inserts/updates/deletes في DuckDB.
- [x] إضافة read overlay للـ inserts/updates/deletes في tile runtime.
- [x] تصميم storage paths الفعلية للـ schema edits.
- [x] تصميم storage paths الفعلية للـ row edits.
- [ ] إنشاء `inserts.parquet`.
- [x] إنشاء `updates.parquet`.
- [x] إنشاء `deletes.parquet`.
- [x] إنشاء `schema_overlay.json`.
- [ ] إضافة service لتسجيل insert.
- [x] إضافة service لتسجيل update.
- [x] إضافة service لتسجيل delete.
- [x] إضافة service لتسجيل schema rename.
- [x] إضافة service لتسجيل schema add/hide.
- [x] تعديل read path ليطبق schema edits.
- [x] تعديل tile path ليطبق schema edits داخل attributes.
- [x] إضافة read overlay يدعم multiple row sidecars مع latest edit wins.
- [x] إضافة logs لتعديلات schema/row edits.

### Validation

- [ ] insert يظهر في الجدول.
- [ ] insert يظهر على الخريطة.
- [ ] update يغير attribute.
- [ ] update geometry يغير bbox والظهور.
- [ ] delete يخفي feature.
- [ ] schema rename يظهر في الجدول بدون rewrite.
- [ ] schema rename يظهر في MVT attributes بدون rewrite.
- [ ] schema add يظهر في الجدول.
- [ ] schema hide لا يمسح الداتا الأصلية.
- [ ] SDK smoke فعلي على test asset مع rollback/fixture.

---

## Phase 7 - Compaction

- [ ] تصميم compaction service.
- [ ] تحديد affected parts من edits.
- [ ] قراءة affected parts فقط.
- [ ] تطبيق inserts/updates/deletes.
- [ ] كتابة parts جديدة temp.
- [ ] validation قبل publish.
- [ ] تحديث hints.
- [ ] تحديث row group index.
- [ ] bump `data_version`.
- [ ] bump `tile_version`.
- [ ] mark edits as compacted.
- [ ] إضافة manual trigger.
- [ ] إضافة threshold trigger.

### Validation

- [ ] compaction لا يغير feature count غلط.
- [ ] updates مدمجة داخل parts الجديدة.
- [ ] deletes غير موجودة بعد compaction.
- [ ] old tile_version لا يختلط مع new tile_version.
- [ ] tile cache يتكسر بعد bump.

---

## Phase 8 - Frontend/Table Polish

- [ ] التأكد أن `get_tile_access` يرجع metadata الجديدة.
- [x] عرض tile zoom policy بشكل readable بدل `[object Object]`.
- [x] عرض tile runtime metadata بشكل readable.
- [ ] إخفاء runtime columns من table UI.
- [ ] إضافة optional advanced toggle لإظهار system columns.
- [ ] التأكد أن MapLibre source/layer min/max zoom صحيح.
- [ ] الحفاظ على PMTiles path لو engine اتغير من config.

### Validation

- [ ] الخريطة تعرض vector layer.
- [ ] legend يعمل.
- [ ] view table يعمل.
- [ ] metadata panel لا يعرض `[object Object]`.
- [ ] source min/max و layer min/max منطقيين.

---

## Phase 9 - Tests & Validation

- [ ] Unit test للـ zoom policy.
- [ ] Unit test للـ multilingual profile classification.
- [ ] Unit test للـ partition assignment.
- [ ] Unit test لعدم تكرار `griidai_fid`.
- [ ] Unit test لقراءة hints.
- [ ] Integration test لـ tile request.
- [ ] Integration test لـ view table.
- [ ] Integration test لـ delta insert/update/delete.
- [ ] Integration test لـ compaction.
- [ ] Storage comparison report.
- [ ] Performance report على ملف صغير.
- [x] Performance report على ملف متوسط.
- [x] Performance report على ملف كبير.

### Validation

- [x] tests pass locally للملفات المعدلة عبر compile/smoke checks.
- [x] Docker stack starts.
- [ ] Upload small vector succeeds.
- [ ] Upload medium vector succeeds.
- [ ] Large asset path لا يفشل بسبب layout.
- [ ] MapLibre render verified.
- [ ] Table view verified.
- [ ] Logs كافية لتشخيص أي failure.

---

## Migration Plan

- [ ] لا نعدل assets القديمة تلقائياً.
- [ ] ندعم legacy read paths.
- [ ] نضيف migration command اختياري.
- [ ] migration تقرأ asset قديم وتكتب layout جديد.
- [ ] migration لا تمسح الملفات القديمة إلا بعد verification.
- [ ] migration report يوضح:
  - [ ] old size.
  - [ ] new size.
  - [ ] feature count.
  - [ ] validation result.

---

## Open Decisions

- [ ] هل نستخدم 25k أم 50k كـ default part target للـ lines؟
- [ ] هل نبدأ بـ grid spatial sorting أم Hilbert sorting؟
- [ ] هل delta layer يدخل في tile rendering من أول release أم table/analysis أولاً؟
- [ ] هل نخلي compaction manual فقط في البداية؟
- [ ] هل نعمل old canonical file مؤقتاً في أول مرحلة ولا ننتقل مباشرة لـ data parts؟

---

## Notes

- `low`, `mid`, و `high` هي intro bands، وليست نسخ كاملة من البيانات.
- feature يظهر في part واحد فقط.
- عند high zoom نقرأ cumulative bands، لكن بفلترة bbox.
- DuckDB pruning يعتمد على Parquet statistics و WHERE filters.
- hints لا تجعل DuckDB يقرأ row group محدد مباشرة، لكنها تقلل paths وتساعد في pruning/debug.
- edit/delta layer هو الحل العملي لتجنب rewrite كامل عند كل تعديل.
