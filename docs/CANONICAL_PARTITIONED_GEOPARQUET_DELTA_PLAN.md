# Canonical Partitioned GeoParquet + Delta Layer Plan

## الهدف

الهدف من الخطة دي إننا نقلل مساحة التخزين، نحافظ على سرعة عرض الـ vector tiles، ونخلي التحليل والجدول والخريطة يقرأوا من نفس مصدر الحقيقة قدر الإمكان.

بدل ما يبقى عندنا:

- ملف GeoParquet كبير للتحليل والجدول.
- ملفات runtime تانية للعرض على الخريطة.
- إعادة بناء runtime كاملة عند أي تعديل.

هنمشي في اتجاه:

- **Canonical Partitioned GeoParquet**: ملفات GeoParquet مقسمة هي مصدر الحقيقة نفسه.
- **Yosegi-style hints**: metadata خفيفة تقول للباك إند و DuckDB يقرأوا إيه بالضبط.
- **Edit/Delta Layer**: طبقة تعديلات صغيرة فوق البيانات الأساسية عشان الإضافة أو التعديل أو الحذف مايعيدش بناء كل الملفات فوراً.
- **Compaction لاحق**: دمج التعديلات في الأجزاء المتأثرة فقط، مش إعادة بناء كل الداتا.

---

## الوضع الحالي

الوضع الحالي في البرنامج:

1. اليوزر يرفع ملف Vector.
2. الباك إند يحوله إلى GeoParquet.
3. الملف الأساسي يتحفظ كـ `purpose=data`.
4. لو DuckDB tiles مفعلة، بنبني runtime artifacts.
5. في الملفات الصغيرة، ممكن نفس ملف GeoParquet يبقى runtime-ready.
6. في الملفات الكبيرة، بنطلع ملفات runtime منفصلة غالباً أعمدتها أقل من الملف الأصلي.
7. الخريطة تقرأ runtime files.
8. الجدول والتحليل يقرأوا الملف الأساسي.

المشكلة هنا إننا بنحتفظ أحياناً بمصدرين:

- ملف كامل للتحليل.
- ملفات runtime للعرض.

وده بيزود مساحة التخزين، وبيخلي التعديل أصعب لأن أي تعديل مهم لازم ينعكس على الاتنين.

---

## القرار المعماري الجديد

هنخلي البيانات الكبيرة تتخزن كـ **parts**، وكل part يبقى GeoParquet كامل schema.

يعني:

- كل feature موجود مرة واحدة فقط.
- كل part فيه الأعمدة الأصلية كلها، مش thin columns بس.
- نفس الـ parts تستخدم للعرض، الجدول، والتحليل.
- hints file يشرح مكان كل part، حدودها الجغرافية، وعدد features، ومستويات الزوم.
- edit/delta layer يمسك التعديلات قبل ما ندمجها في الـ parts.

---

## شكل التخزين المقترح

مثال layout:

```text
asset_{asset_id}/v000001/
  data/
    intro_band=low/spatial_cell=000012/part-000000.parquet
    intro_band=low/spatial_cell=000013/part-000001.parquet
    intro_band=mid/spatial_cell=000045/part-000002.parquet
    intro_band=high/spatial_cell=000088/part-000003.parquet

  edits/
    data_version=000001/
      inserts.parquet
      updates.parquet
      deletes.parquet
      schema_overlay.json

  _manifest/
    yosegi_hints.json
    row_group_index.parquet
    schema.json
```

مهم: `low`, `mid`, و `high` مش معناهم 3 ملفات فقط. دول bands. كل band ممكن يبقى فيه part واحد أو مئات الـ parts حسب حجم الداتا.

---

## معنى إن كل part فيه الداتا الكاملة

المقصود إن كل part يحتوي على:

- geometry.
- كل أعمدة اليوزر الأصلية.
- أعمدة runtime الخاصة بنا.

يعني لو اليوزر رفع ملف فيه:

```text
name, road_type, speed_limit, geometry
```

كل part هيبقى فيه:

```text
name, road_type, speed_limit, geometry,
griidai_fid,
bbox_xmin, bbox_ymin, bbox_xmax, bbox_ymax,
min_zoom, max_zoom,
layer_name
```

كل feature يتخزن في part واحد فقط. لا يوجد duplicate لنفس feature بين low/mid/high.

---

## التقسيم حسب الزوم

كل feature ياخد:

- `min_zoom`: أول زوم يظهر منه.
- `max_zoom`: آخر زوم مسموح يظهر فيه.
- `intro_band`: band الذي يبدأ منه ظهوره.

مثال:

| Feature type | min_zoom | max_zoom | intro_band |
|---|---:|---:|---|
| Major road | 3 | 22 | low |
| Local street | 13 | 22 | high |
| Building footprint | 14 | 22 | high |
| Governorate boundary | 3 | 16 | low |
| POI | 12 | 22 | mid/high حسب التصنيف |

عند طلب tile على زوم منخفض:

- نقرأ فقط parts المناسبة للـ low.

عند طلب tile على زوم متوسط:

- نقرأ low + mid لأن اللي ظهر بدري لازم يفضل ظاهر.

عند طلب tile على زوم عالي:

- نقرأ low + mid + high، لكن فقط الـ parts التي تتقاطع مع bbox الخاص بالتايل.

ده بيحقق:

- الداتا المهمة تظهر بدري.
- التفاصيل الصغيرة تظهر بعد zoom in.
- مفيش duplicate في التخزين.

---

## التقسيم الجغرافي

داخل كل intro band، بنقسم features spatially.

الهدف إن DuckDB مايقراش كل الملف الكبير عشان tile صغير.

كل part يبقى له:

- bbox عام.
- feature_count.
- min/max zoom.
- spatial_cell.
- size.

في المستقبل الأفضل استخدام Hilbert أو Z-order spatial sorting، لكن كبداية ممكن grid-based spatial ordering.

---

## حجم الـ parts

حد 50,000 feature مش معناه 3 ملفات فقط. معناه كل part لا يتجاوز تقريباً هذا العدد.

مثال:

| عدد features | التقسيم المتوقع |
|---:|---|
| 20,000 | part واحد أو قليل |
| 120,000 | 3 parts تقريباً لو target 50k |
| 1,000,000 | حوالي 20 part |

الـ target المقترح حسب نوع الداتا:

| Geometry/profile | Target features per part |
|---|---:|
| Boundaries/polygons كبيرة | 10k - 25k |
| Roads/lines | 25k - 50k |
| Points | 50k - 100k |
| Generic | 25k - 50k |

---

## الأعمدة القياسية داخل كل part

كل part لازم يحتوي على الأعمدة التالية:

```text
griidai_fid
geometry
bbox_xmin
bbox_ymin
bbox_xmax
bbox_ymax
min_zoom
max_zoom
layer_name
```

أعمدة اختيارية مفيدة:

```text
griidai_part_id
griidai_spatial_cell
griidai_hilbert
griidai_mvt_id
```

قواعد مهمة:

- `geometry` في EPSG:4326 / lon-lat.
- GeoParquet metadata موجودة وصحيحة.
- compression = ZSTD level 1.
- row group size مضبوط حسب profile.
- كل أعمدة bbox و zoom و layer_name لا تكون null.

---

## ملف hints

ملف `yosegi_hints.json` هو manifest خفيف يشرح للباك إند أماكن الأجزاء.

مثال مبسط:

```json
{
  "format": "griidai-yosegi-hints-v2",
  "layout": "canonical_partitioned_geoparquet",
  "feature_storage": "single_copy",
  "data_version": 1,
  "tile_version": "v1",
  "crs": "EPSG:4326",
  "geometry_column": "geometry",
  "zoom_bands": {
    "low": { "min_zoom": 0, "max_zoom": 8 },
    "mid": { "min_zoom": 9, "max_zoom": 12 },
    "high": { "min_zoom": 13, "max_zoom": 24 }
  },
  "parts": [
    {
      "part_id": "part-000000",
      "path": "gs://bucket/assets/asset_id/v000001/data/intro_band=low/spatial_cell=000012/part-000000.parquet",
      "intro_band": "low",
      "bbox": [31.1, 29.9, 31.4, 30.2],
      "feature_count": 48211,
      "feature_min_zoom": 3,
      "feature_max_zoom": 22,
      "row_group_count": 2,
      "size_bytes": 12345678
    }
  ]
}
```

الباك إند يستخدمه عشان:

- يحدد layout.
- يحدد parts المتاحة.
- يختار paths صريحة بدل wildcards.
- يقرر أي bands يقرأها حسب الزوم.
- يقلل عدد الملفات المرسلة لـ DuckDB.

---

## Row Group Index

ملف `row_group_index.parquet` اختياري لكنه مهم للأداء والتحليل.

يحتوي على:

```text
part_id
path
row_group_id
bbox_xmin
bbox_ymin
bbox_xmax
bbox_ymax
min_zoom_min
min_zoom_max
max_zoom_min
max_zoom_max
feature_count
compressed_size_bytes
hilbert_min
hilbert_max
```

مهم نفهم إن DuckDB لا نقول له "اقرأ row group رقم 5 فقط" بشكل مباشر في SQL العادي.

لكن لما نكتب Parquet مرتب وبـ statistics صحيحة ونمرر WHERE واضح:

```sql
WHERE min_zoom <= $z
  AND max_zoom >= $z
  AND bbox_xmin <= $tile_xmax
  AND bbox_xmax >= $tile_xmin
  AND bbox_ymin <= $tile_ymax
  AND bbox_ymax >= $tile_ymin
```

DuckDB يقدر يعمل row-group pruning تلقائياً.

الـ row group index يفيدنا في:

- observability.
- debug.
- تقدير نسبة pruning.
- اختيار parts أفضل قبل DuckDB.
- تحسينات مستقبلية.

---

## مسار عرض الخريطة

لما MapLibre يطلب tile:

```text
/api/v1/tiles/duckdb/{asset_id}/{tile_version}/{z}/{x}/{y}.pbf
```

الباك إند يعمل:

1. يحسب bbox للتايل في EPSG:4326 للفلاتر.
2. يحسب bbox في EPSG:3857 للـ MVT.
3. يقرأ `yosegi_hints.json`.
4. يحدد الـ bands المطلوبة:
   - z <= 8: low فقط.
   - z 9-12: low + mid.
   - z >= 13: low + mid + high.
5. يفلتر parts حسب bbox.
6. يمرر explicit file paths إلى DuckDB.
7. DuckDB يقرأ الأعمدة المطلوبة فقط.
8. DuckDB يطبق bbox/zoom filters.
9. DuckDB يحول geometry إلى EPSG:3857.
10. DuckDB يولد MVT بـ `ST_AsMVTGeom` و `ST_AsMVT`.
11. الباك إند يرجع `.pbf` إلى MapLibre.

---

## مسار الجدول والتحليل

بدل ما الجدول والتحليل يقرأوا ملف واحد كبير، هنخليهم يقرأوا كل data parts:

```sql
SELECT *
FROM read_parquet([
  'part-000000.parquet',
  'part-000001.parquet',
  'part-000002.parquet'
], union_by_name = true)
```

لو فيه edit/delta layer، القراءة تبقى:

- base parts.
- plus inserts.
- plus updates.
- minus deletes.
- apply schema overlay.

---

## Edit / Delta Layer

الـ GeoParquet و Parquet بطبيعتهم immutable تقريباً. يعني تعديل عمود أو حذف صف داخل الملف لا يتم in-place بشكل عملي.

عشان كده هنضيف delta layer.

### Inserts

`inserts.parquet` يحتوي features جديدة بنفس schema القياسي.

### Updates

`updates.parquet` يحتوي:

```text
asset_id
griidai_fid
changed_columns
geometry optional
bbox_xmin
bbox_ymin
bbox_xmax
bbox_ymax
min_zoom
max_zoom
updated_at
updated_by
data_version
```

### Deletes

`deletes.parquet` يحتوي:

```text
asset_id
griidai_fid
deleted_at
deleted_by
data_version
```

### Schema Overlay

`schema_overlay.json` يحتوي تغييرات الأعمدة:

```json
{
  "schema_version": 2,
  "added_columns": {
    "risk_score": "DOUBLE"
  },
  "hidden_columns": ["old_column"],
  "renamed_columns": {
    "old_name": "new_name"
  }
}
```

---

## قراءة البيانات مع التعديلات

عند العرض أو التحليل:

1. نقرأ base parts.
2. نستبعد أي `griidai_fid` موجود في deletes.
3. نطبق updates على الصفوف المطابقة.
4. نضيف inserts.
5. نطبق schema overlay.

النتيجة تظهر للمستخدم كأن الملف الأصلي اتعدل، لكن فعلياً لم نعد بناء كل شيء فوراً.

---

## Compaction

بعد فترة، لو التعديلات كبرت، نعمل compaction.

Compaction يعني:

1. نحدد الـ parts المتأثرة فقط.
2. نقرأها.
3. نطبق edits الخاصة بها.
4. نكتب parts جديدة بدلاً منها.
5. نحدث manifest.
6. نرفع `data_version` و `tile_version`.
7. نعلم edits القديمة إنها اتطبقت.

متى نعمل compaction؟

- edit count تعدى threshold.
- حجم delta تعدى threshold.
- المستخدم طلب optimize.
- job مجدول بالليل.
- قبل export نهائي.

---

## لماذا هذا أفضل من thin runtime؟

في thin runtime:

- العرض سريع.
- لكن فيه نسخة إضافية.
- الجدول والتحليل يحتاجوا الملف الأصلي.
- التعديلات لازم تنعكس على المصدر والruntime.

في canonical partitioned layout:

- نسخة واحدة أساسية.
- كل part فيه schema كامل.
- العرض والتحليل من نفس المصدر.
- التعديلات تروح delta layer.
- compaction يلم التعديلات لاحقاً.

---

## Backward Compatibility

لازم ندعم layouts القديمة والجديدة:

| Layout | الاستخدام |
|---|---|
| `single_runtime_ready_parquet` | الملفات الصغيرة الحالية |
| `zoom_pyramid` | runtime القديم |
| `canonical_partitioned_geoparquet` | الهدف الجديد |

الأصول القديمة تفضل شغالة.

الأصول الجديدة تستخدم layout الجديد بعد تفعيل config.

---

## التغييرات المطلوبة في الباك إند

### Pipeline

- إضافة writer جديد لـ canonical partitioned data.
- إلغاء الاعتماد على thin runtime كمسار أساسي.
- كتابة full-schema parts.
- كتابة hints و row group index.

### Asset Files

- دعم أكثر من `purpose=data`.
- إضافة مفهوم data parts.
- عدم افتراض إن `asset.geoparquet` ملف واحد دائماً.

### DuckDB Tile Runtime

- دعم `canonical_partitioned_geoparquet`.
- اختيار parts من hints.
- قراءة cumulative bands حسب الزوم.
- SQL projection يقرأ فقط الأعمدة اللازمة للـ MVT.

### DuckDB Analysis Service

- `resolve_asset_sql()` لازم يدعم read_parquet على list of parts.
- دعم `union_by_name=true`.
- دعم delta layer لاحقاً.

### Table View

- يعرض أعمدة اليوزر الأصلية.
- يخفي أعمدة runtime افتراضياً.
- يقرأ من data parts + delta layer.

### Edits

- endpoints أو services للتعديل.
- تخزين inserts/updates/deletes/schema overlay.
- قراءة merged view.
- compaction job.

---

## Config المقترح

```text
VECTOR_TILE_STORAGE_LAYOUT=canonical_partitioned_geoparquet
VECTOR_TILE_LEGACY_RUNTIME_ENABLED=true
VECTOR_TILE_PARTITION_MAX_FEATURES_PER_FILE=50000
VECTOR_TILE_PARTITION_SPLIT_THRESHOLD_BYTES=524288000
VECTOR_TILE_ROW_GROUP_SIZE=50000
VECTOR_TILE_PARQUET_COMPRESSION=zstd
VECTOR_TILE_PARQUET_COMPRESSION_LEVEL=1
VECTOR_DELTA_LAYER_ENABLED=true
VECTOR_DELTA_COMPACTION_MAX_EDIT_RATIO=0.10
VECTOR_DELTA_COMPACTION_MAX_BYTES=268435456
```

---

## Logging المطلوب

وقت preprocessing:

- asset_id.
- input file size.
- detected profile.
- feature_count.
- geometry_types.
- selected layout.
- number of parts.
- total parts size.
- hints path.
- processing duration.
- upload-to-GCS duration.

وقت tile request:

- asset_id.
- tile_version.
- z/x/y.
- tile bbox.
- selected layout.
- selected bands.
- candidate parts count.
- pruned parts count.
- DuckDB query time.
- MVT size.
- empty/full tile.

وقت edit:

- edit type.
- affected feature count.
- affected part ids.
- delta file size.
- whether compaction required.

---

## Verification Plan

### Preprocessing

- مجموع features في parts = مجموع features الأصلي.
- كل `griidai_fid` يظهر مرة واحدة فقط.
- كل part فيه schema كامل.
- كل part فيه GeoParquet metadata صحيحة.
- hints paths كلها موجودة.

### Tile Rendering

- low zoom يقرأ low فقط.
- mid zoom يقرأ low + mid.
- high zoom يقرأ low + mid + high.
- bbox filters تمنع قراءة parts خارج التايل.
- MapLibre يعرض الداتا بدون shift.

### Table / Analysis

- view table يعرض أعمدة اليوزر الأصلية.
- count من parts يساوي count الأصلي.
- sample rows تطابق المصدر.
- runtime columns مخفية افتراضياً من UI.

### Delta Layer

- insert يظهر في الجدول والخريطة.
- update يغير القيمة/geometry.
- delete يخفي feature.
- schema add/hide يظهر صح.
- compaction لا يفقد features.

### Storage

- مقارنة الحجم:
  - old canonical + thin runtime.
  - new canonical partitioned parts only.
- الهدف إن large assets تقل فيها duplication.

---

## الخلاصة

المسار الجديد هو:

```text
Upload
-> Convert/normalize to GeoParquet schema
-> Add runtime columns
-> Classify zoom policy
-> Partition full-schema GeoParquet parts
-> Write yosegi_hints.json + row_group_index.parquet
-> Asset ready
-> MapLibre requests z/x/y
-> Backend selects parts from hints
-> DuckDB reads explicit parts and generates MVT
-> Table/analysis read same parts
-> Edits go to delta layer
-> Compaction rewrites only affected parts later
```

ده بيدينا أقل تكرار ممكن عملياً، مع أداء جيد جداً، وإمكانية تعديل بدون rebuild كامل في كل مرة.
