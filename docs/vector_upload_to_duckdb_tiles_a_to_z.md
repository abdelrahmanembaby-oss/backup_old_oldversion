# Vector Upload to DuckDB Tiles - A to Z

Last updated: 2026-05-26

هذه الوثيقة تشرح فيتشر عرض ملفات الـ Vector على الخريطة من أول لحظة يختار فيها المستخدم ملفا ويرفعه، لحد ما MapLibre يطلب tiles ويرسمها. الهدف أن تكون مرجعا واحدا للـ Backend والـ Frontend والـ QA، وتوضح ما هو مطبق حاليا وما هو مخطط لاحقا.

## 1. الصورة الكبيرة

الفيتشر مبنية على أن ملف الـ Vector لا يتم عرضه مباشرة كما رفعه المستخدم. الملف يمر بسلسلة خطوات:

1. المستخدم يرفع ملفا أو مجموعة ملفات.
2. الـ Backend ينشئ Asset وUpload records ويرفع الملفات الأصلية إلى GCS.
3. بعد اكتمال كل ملفات الـ asset، يبدأ Scout/Ingest task.
4. الـ Scout يحدد نوع الملف، هل هو vector، ويقرأ CRS/bounds/schema/layers.
5. Pipeline الـ Vector يحول المصدر إلى GeoParquet canonical data artifact.
6. Pipeline الـ DuckDB runtime يبني GeoParquet إضافي مخصوص للـ tiles.
7. الـ asset يصبح map-ready عندما `tile_runtime.status=ready` وملف `tile_runtime` موجود.
8. الـ Frontend يطلب `get_tile_access` للـ asset داخل session محددة.
9. الـ Backend يرجع URL موقعة ومحددة بالـ user/session/asset/tile_version.
10. MapLibre يطلب `/tiles/duckdb/{asset_id}/{tile_version}/{z}/{x}/{y}.pbf`.
11. Backend يستخدم DuckDB لقراءة runtime parquet ويولد MVT tile ديناميكي.
12. tile الناتجة تدخل Redis/L1 cache ثم ترجع إلى MapLibre للرسم.

```mermaid
flowchart LR
    A["User selects vector files"] --> B["Frontend groups upload files"]
    B --> C["Backend creates Asset + Upload rows"]
    C --> D["Files uploaded to GCS"]
    D --> E["Upload complete"]
    E --> F["Asset -> pending_ingest"]
    F --> G["Scout task"]
    G --> H["Vector preprocessing"]
    H --> I["Canonical GeoParquet data"]
    I --> J["DuckDB tile runtime GeoParquet"]
    J --> K["Asset map-ready"]
    K --> L["get_tile_access"]
    L --> M["MapLibre z/x/y tile requests"]
    M --> N["DuckDB ST_AsMVT"]
    N --> O["Redis/L1 cache"]
    O --> P["Layer rendered on map"]
```

## 2. أنواع ملفات الـ Vector المدعومة

المنظومة تتعامل مع الـ Vector كـ GIS dataset، وليس فقط ملف واحد ثابت.

أهم الأشكال المتوقعة:

- Shapefile: مجموعة ملفات بنفس الاسم، أهمها `.shp`, `.dbf`, `.shx` ومعها غالبا `.prj`. الـ Backend يتحقق أن ملفات الـ sidecar المطلوبة موجودة.
- GeoJSON/JSON: ملف واحد يحتوي features وgeometry.
- GeoPackage: ملف `.gpkg`، لكن لو يحتوي أكثر من spatial layer، الـ pipeline الحالي يرفضه ويطلب رفع كل layer منفصلة.
- KML/other OGR-readable vector formats: تعتمد على discovery/conversion.
- GeoParquet/Parquet spatial: يمكن استخدامه كمصدر إذا كان يحتوي geometry صحيحة.
- CSV/tabular: لا يصبح vector إلا إذا كان النظام يعرف منه geometry أو إحداثيات بشكل واضح. غير ذلك يعامل كـ tabular وليس map vector layer.
- Data generated internally مثل Overture/Earth Explorer: تدخل نفس منطق assets/artifacts إذا تم تسجيلها كـ vector asset.

مهم: الـ Shapefile ليس `.shp` وحده. لو نقصت ملفات مثل `.dbf` أو `.shx` غالبا لن يمر upload readiness أو discovery.

## 3. Frontend Upload Flow

في الفرونت، المستخدم يختار ملفا أو أكثر. قبل الرفع:

1. يتم تجميع الملفات المرتبطة ببعضها، خصوصا Shapefile sidecars.
2. يتم إرسال metadata عن الملفات للـ Backend مثل الاسم، الحجم، النوع المتوقع.
3. يتم عمل preflight/quota validation.
4. الـ Backend يرجع resumable upload URLs لكل ملف.
5. الفرونت يرفع الملفات إلى GCS مباشرة عبر resumable upload.
6. بعد نجاح كل ملف، الفرونت ينادي complete upload لذلك الملف.
7. عندما تكتمل كل الملفات المطلوبة لنفس asset، الـ Backend يطلق ingest/scout task.

الـ UI عادة يعرض progress على مرحلتين:

- transfer progress أثناء رفع bytes إلى GCS.
- processing progress بعد اكتمال الرفع وبدء preprocessing.

## 4. Backend Upload Records

الملفات الرئيسية:

- `app/services/upload_service.py`
- `app/schemas/uploads.py`
- `app/models/files.py`

عند init upload:

1. يتم التأكد أن المستخدم مالك الـ session.
2. يتم تحديد kind مبدئي للـ asset من `ingestion_type` أو امتدادات الملفات.
3. يتم إنشاء `Asset` بحالة `uploading`.
4. يتم إنشاء `Upload` record لكل ملف.
5. يتم إنشاء resumable GCS URL لكل ملف.
6. يتم حفظ كل شيء في DB.

عند complete upload:

1. يتم قفل Upload row.
2. يتم التأكد أن المستخدم صاحب الـ asset.
3. يتم تحويل upload المكتمل إلى `AssetFile` purpose=`original`.
4. يتم فحص هل كل الملفات المطلوبة اكتملت.
5. إذا اكتملت، يتم نقل asset إلى `pending_ingest`.
6. يتم عمل commit فوري بعد `pending_ingest` حتى لا يرى Celery/Scout حالة قديمة مثل `uploading`.
7. يتم إطلاق `scout_asset_task`.

Status transitions المتوقعة:

```text
uploading
  -> pending_ingest
  -> scouting / processing
  -> ready
```

أو في حالات الفشل:

```text
uploading/pending_ingest/processing
  -> action_required
  -> failed/cancelled حسب نوع المشكلة
```

## 5. Scout and Discovery

بعد اكتمال الرفع، الـ Scout يقرأ الملفات الأصلية من GCS ويحدد هل الـ asset قابل للمعالجة.

مسؤوليات الـ Scout:

- التأكد أن الملفات قابلة للقراءة من GCS.
- تحديد kind النهائي: vector/raster/tabular.
- اكتشاف spatial layers.
- استخراج CRS.
- استخراج bounds.
- استخراج schema.
- استخراج geometry types.
- اكتشاف مشاكل مثل missing CRS أو corrupt file.

لو الملف Vector لكن CRS مفقود:

- النظام لا يفترض CRS بشكل عشوائي في مرحلة discovery.
- الـ asset قد يتحول إلى `action_required`.
- المستخدم يحتاج يضيف CRS أو يرفع `.prj`/metadata صحيحة.

لو الملف يحتوي أكثر من spatial layer:

- الـ pipeline الحالي يرفض multi-layer vector source.
- الرسالة تطلب رفع كل layer كـ asset منفصل.

## 6. Vector Preprocessing Pipeline

الملف الرئيسي:

```text
app/services/gis/vector/pipeline.py
```

الـ pipeline يبدأ بعد أن يثبت Scout أن الملف spatial vector صالح.

الخطوات:

1. `discover_vector_source(file_path)` يحدد الـ layers.
2. يتم التأكد أن هناك layer spatial واحدة فقط.
3. `validate_crs(layer.crs)` يتأكد أن CRS معروف.
4. يتم التحقق من bounds لو CRS geographic لتجنب ملفات latitude/longitude مقلوبة أو CRS خطأ.
5. يتم اختيار اسم آمن للـ layer.
6. `convert_layer_to_geoparquet(...)` يحول المصدر إلى GeoParquet.
7. `build_vector_asset_metadata(...)` يبني metadata أساسية.
8. `infer_zoom_policy(...)` يحدد سياسة الزوم.
9. `build_duckdb_tile_runtime(...)` يبني runtime artifact للـ tiles.
10. يتم تسجيل artifacts في manifest.

## 7. Conversion to Canonical GeoParquet

الملف الرئيسي:

```text
app/services/gis/vector/conversion.py
```

الفكرة:

- الكتابة تتم أثناء preprocessing.
- القراءة وقت الـ runtime تتم بواسطة DuckDB فقط.
- لا نخلط engines وقت الرندر.

التحويل يستخدم:

- `ogr2ogr -f Parquet` إذا كان متاحا.
- fallback إلى GeoPandas/PyArrow إذا لم يكن `ogr2ogr` متاحا أو لم يدعم الحالة.

الناتج canonical data artifact:

- purpose=`data`
- file_format=`geoparquet`
- يحتوي geometry وattributes.
- metadata تشمل schema, bounds, geometry_types, feature_count, layer_name.

هذا الملف هو نسخة بيانات محسنة، لكنه ليس بالضرورة الملف الذي يقرأه tile runtime مباشرة.

## 8. Zoom Policy

الملف الرئيسي:

```text
app/services/gis/vector/zoom_policy.py
```

سياسة الزوم تحدد متى تظهر الطبقة أو feature معينة. هي مبنية على patterns شائعة في OpenMapTiles/Mapbox Streets، لكنها معممة لملفات المستخدم.

السياسة تخزن في:

```text
asset.metadata_["tile_zoom_policy"]
```

أمثلة profiles الحالية:

| Profile | Min Zoom | Max Zoom | معنى الاستخدام |
| --- | ---: | ---: | --- |
| `boundary` | 0 | 14 | حدود دول/محافظات/مناطق إدارية |
| `water` | 0 | 16 | بحار/أنهار/بحيرات |
| `place` | 0 | 16 | أماكن وتسميات |
| `road` | 3 | 16 | طرق حسب الهرمية |
| `landuse` | 5 | 16 | استخدامات أراضي |
| `poi` | 5 | 17 | نقاط اهتمام |
| `rail` | 8 | 16 | سكك حديد ومترو |
| `building` | 13 | 16 | مباني |
| `address` | 16 | 17 | عناوين |
| `generic_vector` | 0 | 16 | fallback عام لبيانات المستخدم |

بالنسبة للحدود الإدارية، يوجد mapping حسب `admin_level`:

| admin_level | min_zoom |
| ---: | ---: |
| 2 | 0 |
| 3 | 3 |
| 4 | 4 |
| 5 | 6 |
| 6 | 8 |
| 7 | 10 |
| 8 | 11 |
| 9 | 12 |
| 10 | 13 |

مثال مهم:

- ملف محافظات أو boundaries يجب أن يستخدم profile=`boundary`.
- لذلك يمكن أن يبدأ من zoom منخفض مثل z0/z4/z6 حسب admin level.
- لو ملف محافظات ظهر فقط عند z8 سابقا، فذلك كان بسبب تصنيفه `generic_vector` أو min_zoom قديم داخل runtime parquet.

## 9. DuckDB Tile Runtime Build

الملف الرئيسي:

```text
app/services/gis/vector/yosegi_runtime.py
```

## 9.1 دور Yosegi بالضبط

لازم نفرق بين ثلاث طبقات:

1. ملف المستخدم الأصلي:

```text
Shapefile / GeoJSON / GPKG / KML / GeoParquet / ...
```

2. ملف GeoParquet canonical:

```text
purpose=data
```

هذا هو الملف الموحد بعد أن نفهم نوع الملف ونقرأه ونحوله إلى GeoParquet في CRS واضح، غالبا `EPSG:4326`.

3. ملف Yosegi/DuckDB tile runtime:

```text
purpose=tile_runtime
```

هذا هو الملف الذي يستخدمه DuckDB وقت طلب tiles. هو ليس مجرد copy من GeoParquet، لكنه نسخة مجهزة للرندر السريع.

دور Yosegi المقصود في المعمارية:

- يأخذ GeoParquet canonical كمدخل.
- يحلل نوع الطبقة وخصائصها.
- يطبق zoom policy.
- يضيف أعمدة pruning:
  - `bbox_xmin`
  - `bbox_xmax`
  - `bbox_ymin`
  - `bbox_ymax`
  - `min_zoom`
  - `max_zoom`
  - `layer_name`
- يحسب `min_zoom` و`max_zoom` لكل feature.
- يرتب البيانات بطريقة تساعد DuckDB/Parquet row-group pruning.
- في النسخة الكاملة، يقسم البيانات إلى pyramids/zoom bands وملفات متعددة.
- في النسخة الكاملة، ينتج simplified geometry لكل مستويات zoom حتى لا نرسم geometry تفصيلية جدا عند zoom منخفض.

الصورة المطلوبة للـ Full Yosegi Pyramids:

```text
canonical.geo.parquet
  -> yosegi/
      zoom_band=low/
        part_0000.parquet
      zoom_band=mid/
        part_0000.parquet
      zoom_band=high/
        part_0000.parquet
      yosegi_hints.json
```

الـ `yosegi_hints.json` يصف:

- أسماء الملفات الصريحة لكل zoom band.
- حدود كل band.
- layer name.
- tile_version.
- schema.
- هل توجد simplified geometry columns.
- إعدادات compression/row-group.

الحالة الحالية في الكود:

- نحن لا نشغل مكتبة Yosegi الخارجية كـ full pyramids engine.
- نحن نطبق contract قريب من Yosegi داخل `yosegi_runtime.py`.
- أصبح التنفيذ always partitioned:
  - كل الملفات، صغيرة أو كبيرة، تتحول إلى zoom pyramid بملفات `zoom_band=low/mid/high`.
  - كل zoom band يمكن أن يتقسم إلى أجزاء أصغر `part_0000.parquet`, `part_0001.parquet` حسب `VECTOR_TILE_PARTITION_MAX_FEATURES_PER_FILE`.

```text
all vector assets:
  layout=zoom_pyramid
  explicit_path_count=N
  partitioned=true
```

- الـ DuckDB renderer يقرأ `tile_runtime.layout` ويختار الملفات المناسبة حسب `z`.
- لا يوجد استخدام فعلي لـ `geom_z0_6` أو `geom_z7_12` وقت الرندر حتى الآن.

إذن الاسم الأدق للحالة الحالية:

```text
Always-partitioned Yosegi-style DuckDB tile runtime
```

وليس:

```text
External Yosegi library execution with simplified geometry pyramids
```

الهدف النهائي:

```text
User file
  -> discovery
  -> canonical GeoParquet
  -> Yosegi pyramids
  -> DuckDB reads only matching explicit files
  -> MVT tiles
  -> MapLibre
```

## 9.2 كيف نحدد الزوم؟

الزوم لا يتحدد من حجم الملف فقط. يتحدد من `tile_zoom_policy`.

الملف الرئيسي:

```text
app/services/gis/vector/zoom_policy.py
```

الـ pipeline يستدعي:

```text
infer_zoom_policy(layer_name=display_name, metadata=asset_metadata)
```

ويقرر profile بناء على:

- اسم الطبقة أو اسم الملف.
- geometry type.
- أسماء الأعمدة الموجودة في schema.
- وجود أعمدة مثل:
  - `class`
  - `type`
  - `admin_level`
  - `rank`
  - `area`
- كلمات دلالية في الاسم مثل:
  - roads/highways
  - boundary/governorate/admin
  - building
  - poi
  - water
  - landuse

بعد اختيار profile، نحصل على policy مثل:

```json
{
  "profile": "boundary",
  "min_zoom": 0,
  "max_zoom": 14,
  "low_zoom": 0,
  "mid_zoom": 6,
  "high_zoom": 10,
  "priority_column": "admin_level",
  "class_column": "admin_level",
  "class_min_zoom": {
    "2": 0,
    "3": 3,
    "4": 4,
    "5": 6,
    "6": 8,
    "7": 10,
    "8": 11,
    "9": 12,
    "10": 13
  }
}
```

ثم runtime builder يكتب لكل feature:

```text
min_zoom = feature-specific min zoom
max_zoom = profile max zoom
```

مثال:

- لو الطبقة `governorates` أو `admin boundaries`:
  - profile=`boundary`
  - المحافظات أو حدود إدارية كبيرة تظهر من zoom منخفض.
- لو الطبقة `roads`:
  - profile=`road`
  - motorways تظهر بدري.
  - residential/service/path تظهر متأخر.
- لو الطبقة `buildings`:
  - profile=`building`
  - تبدأ غالبا من z13.

في Full Yosegi Pyramids، نفس السياسة تستخدم أيضا لتحديد أي feature يدخل أي zoom band، وأي نسخة geometry مبسطة تستخدم عند كل band.

## 9.3 ماذا يحدث وقت طلب tile من الفرونت؟

عندما MapLibre يكون عند zoom معين وtile معينة، يطلب:

```text
/tiles/duckdb/{asset_id}/{tile_version}/{z}/{x}/{y}.pbf
```

الـ Backend لا يستقبل bbox من الفرونت مباشرة. هو يستقبل:

```text
z, x, y
```

ثم يحسب داخليا:

- bbox في `EPSG:4326` للفلترة السريعة.
- bbox في `EPSG:3857` للرندر داخل `ST_AsMVTGeom`.

في النسخة الحالية:

- DuckDB يقرأ runtime parquet الواحد.
- SQL يفلتر:

```sql
WHERE min_zoom <= z
  AND max_zoom >= z
  AND bbox_xmin <= tile_xmax
  AND bbox_xmax >= tile_xmin
  AND bbox_ymin <= tile_ymax
  AND bbox_ymax >= tile_ymin
```

في Full Yosegi Pyramids:

- الـ Backend سيقرأ `yosegi_hints.json`.
- يعرف من `z` أي zoom band مناسب.
- يمرر إلى DuckDB قائمة ملفات صريحة فقط:

```sql
read_parquet([
  'gs://bucket/.../zoom_band=low/part_0000.parquet',
  'gs://bucket/.../zoom_band=low/part_0001.parquet'
])
```

بدلا من قراءة runtime file واحد.

بعد ذلك:

1. DuckDB يقرأ الملفات المناسبة.
2. DuckDB يستخدم bbox/min_zoom/max_zoom pruning.
3. DuckDB يحول geometry من `EPSG:4326` إلى `EPSG:3857`.
4. DuckDB يحول features إلى MVT bytes.
5. Backend يرجع `.pbf`.
6. MapLibre يرسمها.

هذا هو الجزء الذي يحول canonical GeoParquet إلى artifact مخصص للرندر السريع بالـ tiles.

ما يفعله runtime builder:

1. يقرأ GeoParquet بواسطة GeoPandas.
2. يتأكد أن geometry موجودة.
3. يحول CRS إلى `EPSG:4326` لو كان مختلفا.
4. يوحد اسم عمود geometry إلى `geometry`.
5. يضيف `griidai_fid` لو غير موجود.
6. يحسب bbox لكل feature:
   - `bbox_xmin`
   - `bbox_xmax`
   - `bbox_ymin`
   - `bbox_ymax`
7. يضيف `layer_name`.
8. يحسب `min_zoom` و`max_zoom` لكل feature من `tile_zoom_policy`.
9. يرفض runtime لو أي pruning column فيها null.
10. يرتب الصفوف حسب:
    - `min_zoom`
    - `bbox_xmin`
    - `bbox_ymin`
    - `bbox_xmax`
    - `bbox_ymax`
11. يكتب GeoParquet مضغوط.
12. يكتب hints JSON.
13. يرجع metadata توضع داخل `asset.metadata_.tile_runtime`.

أعمدة pruning المهمة:

```text
bbox_xmin
bbox_xmax
bbox_ymin
bbox_ymax
min_zoom
max_zoom
layer_name
```

ملاحظة مهمة: Parquet لا يحتوي relational `NOT NULL constraint` مثل database. نحن نضمن non-null فعليا بالتحقق قبل الكتابة وبأن schema/values لا تحتوي nulls في هذه الأعمدة.

## 10. Artifacts الناتجة

بعد نجاح preprocessing، الـ manifest يسجل artifacts مثل:

1. Canonical data artifact:

```text
purpose=data
file_format=geoparquet
```

2. DuckDB tile runtime artifact:

```text
purpose=tile_runtime
file_format=geoparquet
```

3. Hints artifact:

```text
purpose=tile_runtime_hints
file_format=json
```

الـ runtime metadata الحالية:

```json
{
  "engine": "duckdb",
  "status": "ready",
  "tile_version": 1,
  "layout": "zoom_pyramid",
  "layer_name": "layer_name",
  "hints_format": "griidai-yosegi-hints-v1",
  "explicit_path_count": 3,
  "partitioned": true,
  "zoom_filter_mode": "bands_and_columns",
  "partition_strategy": "always_zoom_pyramid",
  "partition_max_features_per_file": 50000,
  "file_size_bytes": 12345,
  "row_group_size": 50000,
  "cache_schema_version": "..."
}
```

الحالة الحالية:

- كل الملفات تنتج runtime parquet متعدد حسب zoom bands:
  - `layout=zoom_pyramid`
  - `partitioned=true`
  - `zoom_bands=[low, mid, high]`
- كل zoom band قد يحتوي على أكثر من part حسب `VECTOR_TILE_PARTITION_MAX_FEATURES_PER_FILE`.
- لا يتم استخدام wildcards وقت runtime.
- الـ renderer يختار explicit files من AssetFiles metadata حسب `layout` و`z`.

المخطط لاحقا:

- إضافة simplified geometry فعلية لكل band.
- استخدام `yosegi_hints.json` كمصدر storage-path كامل بدلا من الاعتماد على AssetFiles metadata فقط.
- دعم أكثر من part داخل نفس band عند الحاجة.

## 11. متى يصبح الملف جاهزا للعرض على الخريطة؟

الـ asset يظهر كـ قابل للعرض عندما:

1. `asset.status` يسمح بالعرض.
2. `asset.kind == vector`.
3. إعدادات النظام تستخدم `VECTOR_TILE_ENGINE=duckdb`.
4. `asset.metadata_.tile_runtime.status == ready`.
5. `asset.metadata_.tile_runtime.engine == duckdb`.
6. يوجد `AssetFile` active بـ purpose=`tile_runtime`.

الملف الرئيسي الذي يحدد map readiness في catalog:

```text
app/api/v1/files.py
```

لو `tile_runtime` غير جاهز:

- قد يظهر الملف مرفوعا في Data Catalog.
- لكنه لن يكون map-ready.
- أو `get_tile_access` يرجع 409 بسبب runtime غير جاهز.

## 12. Frontend Map Rendering

الملفات المهمة:

```text
GriidAi-Frontend/src/hooks/useVectorTileSource.ts
GriidAi-Frontend/src/pages/Session/MainPanel/MapSection/Layers/VectorLayers/VectorLayers.tsx
GriidAi-Frontend/src/pages/Session/MainPanel/MapSection/Layers/ThematicLayers/ThematicLayer.tsx
```

عند تفعيل layer على الخريطة:

1. الـ component يعرف `assetId` و`sessionId`.
2. `useVectorTileSource` ينادي:

```text
GET /api/v1/visualizations/tiles/access?type=duckdb&asset_id=...&session_id=...
```

3. الـ Backend يرجع:
   - `url`
   - `token`
   - `expires_at`
   - `metadata`
   - `render_contract` لو موجود

4. الـ hook يستخرج:
   - layer name
   - geometry type
   - minzoom
   - maxzoom
   - bounds

5. الـ hook يخزن metadata في Redux:

```text
setVectorLayerMetadata({ assetId, metadata })
```

6. MapLibre يستخدم URL بالشكل:

```text
/api/v1/tiles/duckdb/{asset_id}/{tile_version}/{z}/{x}/{y}.pbf?api_key=...
```

7. الـ layers ترسم حسب geometry:
   - Polygon: fill/outline
   - LineString: line
   - Point: circle/symbol

## 13. get_tile_access Contract

الملف الرئيسي:

```text
app/api/v1/visualizations.py
```

في حالة `type=duckdb`:

1. يتأكد أن `VECTOR_TILE_ENGINE=duckdb`.
2. يتأكد أن asset موجود داخل session الحالية.
3. يتأكد أن `tile_runtime` جاهز.
4. يتأكد أن runtime artifact موجود.
5. يقرأ `tile_version`.
6. يصدر JWT قصير العمر يحتوي:

```json
{
  "asset_id": "...",
  "user_id": "...",
  "session_id": "...",
  "tile_version": 1,
  "engine": "duckdb",
  "exp": "..."
}
```

7. يرجع tile URL يحتوي `tile_version`.

لماذا `tile_version` في URL؟

- لكسر كاش المتصفح/CDN/Redis عند إعادة معالجة asset.
- أي reprocess يجب أن يزيد `tile_version`.
- URL القديم يصبح stale ولا يخدم data قديمة بالخطأ.

## 14. Tile Endpoint Security

الملف الرئيسي:

```text
app/api/v1/tiles.py
```

كل طلب tile يمر بالتحقق التالي:

1. وجود token في `api_key` أو header `x-api-key`.
2. token صالح وغير منتهي.
3. token يحتوي نفس:
   - `asset_id`
   - `tile_version`
   - `engine=duckdb`
4. يتم تحميل asset من DB.
5. يتم التأكد أن:
   - `payload.session_id == asset.session_id`
   - `payload.user_id == asset.user_id`
6. يتم التأكد أن runtime ready.
7. يتم التأكد أن `tile_version` ما زال هو الحالي.
8. يتم التأكد أن runtime file موجود.

لو token لمستخدم آخر أو session أخرى:

```text
403 AUTH_TILE_TOKEN_SCOPE_MISMATCH
```

الـ response header:

```text
Cache-Control: private, max-age=...
```

هذا مهم لأن بيانات المستخدم private. Redis cache داخلي ومشترك بين السيرفرات، لكن المفتاح نفسه scoped بالـ user/session، والـ tile endpoint لا يعطي tile إلا بعد token scope validation.

## 15. DuckDB Tile Rendering

الملف الرئيسي:

```text
app/services/gis/duckdb_tiles.py
```

عند طلب tile:

1. يتم بناء cache key.
2. يتم البحث في L1 memory cache.
3. يتم البحث في Redis.
4. لو لا يوجد cache hit، يتم أخذ lock خاص بنفس tile key.
5. يتم حل runtime parquet URL:
   - `gs://bucket/path` إذا HMAC credentials متاحة.
   - أو signed HTTPS URL مع cache داخلي قصير.
6. يتم حساب bbox للـ tile في:
   - `EPSG:4326` للـ scalar pruning.
   - `EPSG:3857` للـ `ST_AsMVTGeom`.
7. يتم اختيار buffer حسب zoom.
8. يتم بناء SQL.
9. DuckDB يقرأ parquet ويولد MVT.
10. الناتج يحفظ في L1/Redis.
11. يرجع bytes إلى MapLibre.

## 16. DuckDB SQL Shape

الشكل العام للـ SQL:

```sql
WITH tile_features AS (
    SELECT
        ST_AsMVTGeom(
            ST_Transform("geometry", 'EPSG:4326', 'EPSG:3857'),
            ST_MakeBox2D(
                ST_Point($xmin_3857, $ymin_3857),
                ST_Point($xmax_3857, $ymax_3857)
            ),
            4096,
            $buffer,
            true
        ) AS geom,
        griidai_fid,
        $attribute_projection
    FROM read_parquet('$runtime_parquet_url')
    WHERE min_zoom <= $z
      AND max_zoom >= $z
      AND bbox_xmin <= $tile_xmax_4326
      AND bbox_xmax >= $tile_xmin_4326
      AND bbox_ymin <= $tile_ymax_4326
      AND bbox_ymax >= $tile_ymin_4326
)
SELECT ST_AsMVT(tile_features, '$layer_name')
FROM tile_features
WHERE geom IS NOT NULL
```

نقطتان مهمتان:

- pruning يتم بالأعمدة الرقمية في EPSG:4326.
- الرندر النهائي يتم بعد `ST_Transform` إلى EPSG:3857 حتى لا يحدث tile shift.

## 17. Dynamic Buffer

الـ buffer يحدد مساحة إضافية حول tile لتجنب قطع الخطوط/polygons على حدود tile.

السياسة الحالية:

| Zoom | Buffer |
| ---: | ---: |
| z0-z8 | 256 |
| z9-z12 | 128 |
| z13+ | 64 |

الـ extent ثابت:

```text
4096
```

## 18. Attribute Projection

هدف attribute projection هو تقليل حجم MVT وعدم قراءة أعمدة غير ضرورية.

في `duckdb_tiles.py`:

- لو `attributes_whitelist` موجودة، يتم اختيارها فقط.
- لو غير موجودة، يتم اختيار schema columns بعد استبعاد system columns مثل:
  - `geometry`
  - `geom_z0_6`
  - `geom_z7_12`
  - `griidai_fid`
  - `min_zoom`
  - `max_zoom`
  - `layer_name`
  - `bbox_*`
- يتم تحديد حد أقصى أولي لعدد الأعمدة المختارة.
- النصوص يتم قصها إلى 250 حرفا.
- أنواع غير مدعومة أو `NULL` يتم cast إلى `VARCHAR`.
- الأرقام يتم cast إلى `BIGINT` أو `DOUBLE`.

اللوج المرتبط:

```text
duckdb_tile_attribute_projection_adjusted
```

## 19. Empty Tiles

لو tile لا تحتوي features:

- الـ endpoint يرجع HTTP 200.
- `Content-Type` يظل:

```text
application/vnd.mapbox-vector-tile
```

- payload قد يكون empty bytes أو MVT فارغ حسب نتيجة DuckDB.

لا نستخدم 204 لأن بعض سلوكيات MapLibre مع 204 قد تكون غير مستقرة أو تسبب بقاء tiles قديمة بصريا.

## 20. Cache Model

الكاش عندنا طبقتان:

1. L1 in-memory داخل process.
2. Redis shared cache بين السيرفرات/الـ workers.

الكاش مهم لتقليل ضغط DuckDB. لكن بما أن بيانات المستخدم private، لا نعتمد على “نفس tile لكل الناس”. المفتاح scoped بالـ user/session.

Cache key shape:

```text
vtile:{engine}:{scope}:{asset_id}:{tile_version}:{cache_schema_version}:{style_hash}:{z}:{x}:{y}
```

الـ scope الحالي:

```text
user:{user_id}:session:{session_id}
```

مثال:

```text
vtile:duckdb:user:USER_ID:session:SESSION_ID:ASSET_ID:1:v1:default:8:151:103
```

هذا يعني:

- مستخدمان مختلفان لا يشتركان في نفس cache key.
- نفس المستخدم في session مختلفة لا يشترك في نفس cache key.
- إذا تغير `tile_version` لا يتم استخدام cache قديم.
- إذا تغير شكل SQL أو schema، نرفع `cache_schema_version` لكسر الكاش.

## 21. Cache Stampede Protection

لو عدة requests طلبت نفس tile في نفس اللحظة:

1. أول request يأخذ `asyncio.Lock`.
2. الباقي ينتظر نفس المفتاح.
3. بعد إنتاج tile وتخزينها، الطلبات التالية تقرأ من الكاش.

لو انتظار lock زاد عن timeout:

- الطلب يحسب tile مباشرة بدون انتظار طويل.
- هذا يمنع تعليق الطلبات.

محدودية حالية:

- lock داخل process فقط.
- مع multiple uvicorn workers قد يحدث duplicate compute محدود.
- Redis distributed lock غير مطبق حاليا.

## 22. Redis Failure Behavior

لو Redis وقع أو لم يرد:

- `duckdb_tile_redis_get_failed` يسجل warning.
- الطلب يكمل إلى DuckDB.
- النتيجة تدخل L1 memory cache.
- لو Redis set فشل، يسجل:

```text
duckdb_tile_redis_set_failed
```

هذا يعني أن Redis يحسن الأداء، لكنه ليس شرطا لنجاح tile request.

## 23. Logs and Observability

أهم logs يجب مراقبتها:

Upload:

- `[Upload] Init session ...`
- `[Upload] Promoting file ...`
- `[Upload] Asset ... is fully promoted`
- `[Upload] Triggering GhostTask 'scout_asset_task'`

Runtime build:

- `duckdb_tile_runtime_built`
- `duckdb_tile_runtime_pruning_columns_null`
- `duckdb_tile_runtime_build_failed`
- `duckdb_tile_runtime_to_parquet_options_fallback`

Startup:

- `vector_tile_duckdb_self_test_ok`
- `vector_tile_duckdb_self_test_failed`

Tile access/render:

- `duckdb_tile_cache_hit`
- `duckdb_tile_cache_lock_timeout`
- `duckdb_tile_query_failed`
- `duckdb_tile_rendered`
- `duckdb_tile_endpoint_failed`
- `duckdb_tile_attribute_projection_adjusted`
- `duckdb_tile_redis_get_failed`
- `duckdb_tile_redis_set_failed`

ماذا نريد من أي log عند مشكلة:

- `asset_id`
- `session_id` إن أمكن
- `user_id` عند auth/scope
- `tile_version`
- `z/x/y`
- `phase`
- `error_code`
- `message`
- `runtime.status`
- `runtime.file_size_bytes`
- `zoom_policy.profile`

## 24. Failure Modes

أشهر المشاكل المتوقعة:

| المرحلة | المشكلة | النتيجة |
| --- | --- | --- |
| Upload init | امتداد غير مدعوم | 400 unsupported file type |
| Upload init | Shapefile ناقص sidecars | 400 missing required sidecars |
| Upload | فشل رفع GCS | upload لا يكتمل |
| Complete | المستخدم ليس مالك asset | permission error |
| Scout | الملف غير قابل للقراءة | validation/failed |
| Scout | CRS مفقود | action_required |
| Scout | أكثر من spatial layer | validation error |
| Preprocess | feature_count=0 | validation error |
| Runtime build | pruning columns فيها null | failed |
| Runtime build | DuckDB artifacts فشلت مع engine=duckdb | asset لا يصبح map-ready |
| Tile access | runtime غير جاهز | 409 |
| Tile access | engine conflict | 409 |
| Tile endpoint | token مفقود | 401 |
| Tile endpoint | token ليوزر/session أخرى | 403 |
| Tile endpoint | tile_version قديم | 404 |
| Tile render | DuckDB query failed | 500 |
| Redis | Redis down | fallback إلى DuckDB/L1 |

## 25. PMTiles vs DuckDB Engine

النظام يدعم مسارين حسب config:

```text
VECTOR_TILE_ENGINE=duckdb
```

في هذه الحالة:

- `get_tile_access` يرجع DuckDB tile URL.
- PMTiles access يرفض بـ engine conflict.
- asset لا يعتبر map-ready إلا لو DuckDB runtime جاهز.

```text
VECTOR_TILE_ENGINE=pmtiles
```

في هذه الحالة:

- `get_tile_access` يرجع PMTiles TileJSON/URL.
- DuckDB access يرفض بـ engine conflict.

ممكن أيضا وجود dual-write في preprocessing لبناء artifact أكثر من نوع، لكن المسار الذي يعرضه الفرونت يتحدد بالـ engine المختار.

## 26. ما هو مطبق حاليا وما هو غير مطبق

مطبق حاليا:

- Upload إلى GCS.
- Asset/Upload/AssetFile lifecycle.
- Vector discovery/preprocessing.
- Canonical GeoParquet data artifact.
- DuckDB tile runtime GeoParquet artifact.
- Always-partitioned runtime layout:
  - كل الملفات الجديدة تستخدم `zoom_pyramid`.
  - كل zoom band يتقسم إلى `part_*.parquet` حسب `VECTOR_TILE_PARTITION_MAX_FEATURES_PER_FILE`.
- Zoom policy.
- Runtime pruning columns.
- DuckDB يختار runtime files حسب `layout` و`z`.
- Dynamic MVT endpoint.
- EPSG:4326 filtering + EPSG:3857 rendering.
- Dynamic buffers.
- Attribute projection cleanup.
- L1 + Redis cache.
- Tile token scoped بالـ user/session.
- Private cache-control.
- Versioned URL.

غير مطبق بعد أو جزئي:

- استخدام simplified geometry columns مثل `geom_z0_6` و`geom_z7_12` وقت الرندر.
- قراءة storage paths من `yosegi_hints.json` مباشرة. حاليا الاختيار يتم من AssetFiles metadata.
- distributed lock بين workers.
- row-groups eliminated ratio دقيق من DuckDB profiling.
- auto-migration لكل assets القديمة التي بنيت قبل zoom policy الجديد.

## 27. Checklist لاختبار Vector Upload جديد

بعد رفع vector file:

1. تأكد أن upload اكتمل.
2. راقب أن asset انتقل إلى `pending_ingest`.
3. راقب Scout logs.
4. تأكد أن `asset.status=ready`.
5. تأكد أن `asset.metadata_.tile_zoom_policy` موجود.
6. تأكد أن `asset.metadata_.tile_runtime.status=ready`.
7. تأكد أن هناك `AssetFile` purpose=`tile_runtime`.
8. افتح Data Catalog وتأكد أن eye/map preview متاح.
9. فعل الطبقة.
10. راقب `GET /visualizations/tiles/access`.
11. راقب طلبات `/tiles/duckdb/...pbf`.
12. لو لا تظهر، اختبر tile داخل bounds وعلى zoom داخل min/max.
13. راقب `duckdb_tile_rendered` وحجم `tile_size_bytes`.
14. لو `tile_size_bytes=0`، غالبا tile خارج bounds أو zoom غير مناسب أو filter أزال كل features.
15. لو ظهر cache hit، راقب `duckdb_tile_cache_hit`.

## 28. طريقة التفكير عند layer لا تظهر

لو الملف موجود في Data Catalog لكن لا يظهر على الخريطة، افحص بالترتيب:

1. هل الـ asset فعلا vector؟
2. هل `can_map=true`؟
3. هل `tile_runtime.status=ready`؟
4. هل `get_tile_access` يرجع 200 أم 409/403/404؟
5. هل MapLibre يطلب `.pbf` URLs؟
6. هل tile requests ترجع 200؟
7. هل `tile_size_bytes` أكبر من صفر عند zoom/location مناسبين؟
8. هل minzoom في metadata أكبر من الزوم الحالي؟
9. هل bounds صحيحة؟
10. هل geometry type متطابق مع layer style؟
11. هل layer color/opacity يجعلها غير مرئية؟
12. هل الـ source-layer يطابق `layer_name`؟

## 29. أهم ملفات الكود

Backend:

```text
app/services/upload_service.py
app/api/v1/files.py
app/api/v1/visualizations.py
app/api/v1/tiles.py
app/services/gis/vector/pipeline.py
app/services/gis/vector/conversion.py
app/services/gis/vector/discovery.py
app/services/gis/vector/metadata.py
app/services/gis/vector/zoom_policy.py
app/services/gis/vector/yosegi_runtime.py
app/services/gis/duckdb_tiles.py
app/services/gis/tile_runtime.py
app/services/duckdb_service.py
app/core/config.py
```

Frontend:

```text
src/hooks/useVectorTileSource.ts
src/hooks/useRasterTileAccess.ts
src/pages/Session/MainPanel/MapSection/Layers/VectorLayers/VectorLayers.tsx
src/pages/Session/MainPanel/MapSection/Layers/ThematicLayers/ThematicLayer.tsx
src/redux/slices/mapSlice.ts
src/config/config.ts
```

Docs:

```text
docs/duckdb_yosegi_vector_tiles_architecture.md
docs/DUCKDB_YOSEGI_VECTOR_TILES_PLAN.md
docs/DUCKDB_YOSEGI_VECTOR_TILES_TASKS.md
```

## 30. ملخص تنفيذي للتيم

الـ Vector upload feature عندنا لا تعتمد على إرسال GeoJSON كبير للفرونت. المستخدم يرفع أي dataset vector مدعوم، ثم الـ Backend يحوله إلى GeoParquet canonical، ثم يبني runtime GeoParquet مخصوص للـ tiles. وقت العرض، الفرونت لا يقرأ الملف من GCS مباشرة، بل يطلب access URL من backend، ثم MapLibre يطلب tiles. كل tile تتولد ديناميكيا بواسطة DuckDB من runtime parquet، مع pruning بالـ bbox/zoom، وتحويل هندسي إلى Web Mercator، وكاش scoped بالـ user/session/tile_version.

النتيجة: المستخدم يرى layer private داخل session، قابلة للكاش داخليا بدون تسريب بين المستخدمين، ويمكن كسر الكاش عند أي reprocess بواسطة `tile_version`.
