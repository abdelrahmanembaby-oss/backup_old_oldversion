# Vector Upload to DuckDB Tiles and MapLibre Workflow

هذا الملف يشرح الوورك فلو الحالي من لحظة رفع المستخدم لملف Vector حتى ظهوره على الخريطة داخل MapLibre.

## 1. Upload

عندما يرفع المستخدم ملف Vector، يقوم الـ Backend بإنشاء Asset جديد وتسجيل بياناته الأساسية:

- `asset_id`
- `user_id`
- `session_id`
- `filename`
- `file_type`
- `status`

الملف قد يكون واحدا من الصيغ المدعومة في الـ pipeline، مثل:

- GeoJSON
- Shapefile
- GPKG
- KML
- GeoParquet

بالنسبة للـ Shapefile، يتم رفع أكثر من ملف sidecar، مثل:

- `.shp`
- `.shx`
- `.dbf`
- `.prj`

ولا يبدأ الـ ingestion إلا بعد اكتمال الملفات المطلوبة.

## 2. Upload Commit Verification

قبل تحويل أي upload إلى `AssetFile ACTIVE`، يقوم الـ Backend حاليا بالتأكد من أن الـ resumable upload اكتمل فعلا على GCS.

هذا مهم لأن الـ frontend قد يرسل طلب:

```text
POST /uploads/{upload_id}/complete
```

قبل أن يكون object التخزين ظاهرا ومقروءا بشكل كامل من GCS.

لذلك يقوم `complete_upload` الآن بـ:

- سؤال GCS عن حالة الـ resumable upload.
- التأكد أن الملف موجود فعلا على GCS.
- عمل retries قصيرة إذا كان الملف لم يظهر بعد.
- منع تشغيل الـ scout قبل أن تكون الملفات جاهزة للقراءة.

هذا يمنع race condition كانت قد تؤدي إلى فشل ملفات Shapefile أحيانا رغم أن نفس النظام يعمل مع ملفات أخرى.

## 3. Source Discovery and Metadata Scout

بعد اكتمال الرفع، يبدأ `scout_asset_task`.

هذه المرحلة تقرأ الملف وتحدد:

- نوع الملف.
- هل يحتوي على geometry صالحة.
- نظام الإحداثيات CRS.
- عدد الـ features.
- الـ bounding box.
- الأعمدة الموجودة.
- هل الملف يحتاج تدخل المستخدم، مثل تحديد CRS.

إذا نجح الـ scout، يتم نقل الـ asset إلى مرحلة `processing`.

## 4. Convert to GeoParquet

الـ Vector pipeline يحول المصدر إلى صيغة موحدة:

```text
GeoParquet
```

التخزين الأساسي يكون بنظام:

```text
EPSG:4326
```

أي Longitude / Latitude.

هذا يجعل التخزين أسهل، ويسمح باستخدام فلاتر جغرافية scalar filters بكفاءة داخل DuckDB.

## 5. Runtime Columns

بعد التحويل، يتم تجهيز أعمدة تشغيل مهمة داخل الـ GeoParquet:

```text
bbox_xmin
bbox_xmax
bbox_ymin
bbox_ymax
```

هذه الأعمدة تساعد DuckDB على تقليل كمية البيانات المقروءة باستخدام pruning.

كما يتم تجهيز أعمدة إضافية:

```text
min_zoom
max_zoom
layer_name
griidai_fid
```

وظيفة هذه الأعمدة:

- `min_zoom`: أقل zoom يظهر عنده الـ feature.
- `max_zoom`: أعلى zoom يظهر عنده الـ feature.
- `layer_name`: اسم الطبقة داخل الـ MVT.
- `griidai_fid`: معرف ثابت للـ feature.

## 6. Yosegi-Style Zoom Pyramid

بعد إنشاء GeoParquet، يتم إنشاء runtime artifacts بنظام:

```text
zoom_pyramid
```

حاليا يتم إنتاج ثلاث zoom bands منطقية:

```text
low   -> z0-z8
mid   -> z9-z12
high  -> z13-z24
```

هذه الـ bands موجودة دائما في metadata حتى يكون runtime موحدا، لكن التخزين الفيزيائي ذكي:

- إذا كانت `low/mid/high` تحتوي نفس الـ features ونفس الـ geometry، نكتب ملفات Parquet مرة واحدة فقط داخل `zoom_band=shared`.
- كل band منطقية تحتفظ بمدى الزوم الخاص بها، لكنها تشير إلى نفس `runtime_path_ids` الخاصة بالـ shared files.
- إذا اختلفت الـ features بين bands بسبب `min_zoom/max_zoom` أو تبسيط/تقليل لاحق، نرجع تلقائيا إلى ملفات فيزيائية منفصلة لكل band.

الشكل المنطقي للتقسيم:

```text
asset
└── zoom_pyramid
    ├── low
    │   └── references shared:0
    ├── mid
    │   └── references shared:0
    └── high
        └── references shared:0
```

الشكل الفيزيائي عندما تكون الـ bands متطابقة:

```text
asset
└── zoom_band=shared
    └── part_0000.parquet
```

والشكل الفيزيائي عندما تختلف الـ bands:

```text
asset
├── zoom_band=low
│   └── part_0000.parquet
├── zoom_band=mid
│   └── part_0000.parquet
└── zoom_band=high
    └── part_0000.parquet
```

إذا كان عدد الـ features كبيرا، يمكن أن تظهر أكثر من part داخل نفس الـ band:

```text
low
├── part_0000.parquet
├── part_0001.parquet
└── part_0002.parquet
```

## 7. Runtime Metadata and Hints

بعد إنشاء ملفات runtime، يسجل الـ Backend metadata على الـ asset.

أهم القيم:

```text
layout = zoom_pyramid
partition_strategy = shared_zoom_pyramid_refs أو zoom_pyramid
tile_version = current version
explicit_path_count = number of runtime parquet files
partitioned = true
```

لكل zoom band يتم حفظ:

- اسم الـ band.
- مدى الزوم.
- عدد الملفات.
- paths صريحة لكل ملف.
- عدد الـ features.
- حجم الملف.
- `physical_zoom_band` لتوضيح هل الـ band مخزنة فعلا كـ `low/mid/high` أم تشير إلى `shared`.
- `shared_physical_files=true` عندما تكون الملفات الفيزيائية مشتركة بين أكثر من band.

ولكل `part` يتم حفظ spatial index صغير:

- `bbox`: حدود الجزء بصيغة EPSG:4326.
- `feature_min_zoom`: أقل zoom موجود داخل الجزء.
- `feature_max_zoom`: أعلى zoom موجود داخل الجزء.

هذا الـ index لا يحتوي الداتا نفسها، لكنه يقول للـ Backend هل هذا الجزء يستحق أن يدخل DuckDB أم لا.

الهدف هو ألا يستخدم runtime wildcards مثل:

```text
part_*.parquet
```

بدلا من ذلك يمرر Backend إلى DuckDB قائمة paths صريحة.

هذا يقلل تكلفة ووقت discovery خصوصا مع GCS.

## 8. Asset Ready

عند اكتمال الـ preprocessing بنجاح، تتحول حالة الـ asset إلى:

```text
ready
```

بعدها يظهر الملف في Data Catalog كـ Vector قابل للعرض على الخريطة.

## 9. Frontend Tile Access

عندما يضغط المستخدم على إظهار الطبقة، أو يستخدم `Use in Griid AI`، يطلب الـ frontend من الـ backend بيانات tile access.

يرجع الـ Backend URL مبني على DuckDB runtime، مثل:

```text
/api/v1/tiles/duckdb/{asset_id}/{tile_version}/{z}/{x}/{y}.pbf
```

وجود `tile_version` داخل الـ URL مهم جدا لأنه يكسر الكاش عند إعادة تجهيز الملف أو تحديثه.

## 10. MapLibre Tile Requests

MapLibre لا يحمل الملف كله.

بدلا من ذلك يطلب tiles حسب:

```text
z / x / y
```

مثال:

```text
/api/v1/tiles/duckdb/{asset_id}/1/12/2074/1408.pbf
```

كل tile يمثل جزءا صغيرا من الخريطة عند zoom معين.

## 11. Backend Tile Runtime Selection

عند وصول tile request، يقوم الـ Backend بـ:

1. حساب bbox للتايل بنظام `EPSG:4326`.
2. حساب bbox للتايل بنظام `EPSG:3857`.
3. اختيار zoom band المناسب:

```text
z <= 8   -> low
z <= 12  -> mid
z >= 13  -> high
```

4. جلب explicit parquet paths الخاصة بالـ band.
5. فلترة الـ parts من metadata باستخدام bbox التايل وzoom الحالي.
6. إرسال الأجزاء المتقاطعة فقط إلى DuckDB.
7. بناء SQL query لـ DuckDB.

## 12. DuckDB MVT Generation

DuckDB يقرأ ملفات Parquet مباشرة ويطبق فلاتر:

```sql
min_zoom <= z
AND max_zoom >= z
AND bbox_xmin <= tile_xmax
AND bbox_xmax >= tile_xmin
AND bbox_ymin <= tile_ymax
AND bbox_ymax >= tile_ymin
```

بعد ذلك يتم تحويل الـ geometry من:

```text
EPSG:4326
```

إلى:

```text
EPSG:3857
```

ثم يتم توليد Mapbox Vector Tile باستخدام:

```text
ST_AsMVTGeom
ST_AsMVT
```

الناتج النهائي يكون:

```text
.pbf
```

## 13. Cache

قبل تشغيل DuckDB، يبحث الـ Backend في الكاش.

مفتاح الكاش يجب أن يكون scoped على:

- user
- asset
- tile version
- z/x/y

هذا مهم حتى لا تظهر بيانات مستخدم لمستخدم آخر.

إذا وجد نفس التايل في الكاش، يتم إرجاعه مباشرة بدون إعادة تشغيل DuckDB query.

## 14. Empty Tiles

إذا لم يحتوي التايل على features، لا يرجع الـ Backend:

```text
204 No Content
```

بدلا من ذلك يرجع:

```text
HTTP 200
Content-Type: application/vnd.mapbox-vector-tile
Empty MVT buffer
```

هذا أكثر ثباتا مع MapLibre.

## 15. MapLibre Rendering

الـ frontend يستقبل الـ `.pbf` tiles ويضيفها إلى MapLibre كـ vector source.

بعد ذلك يضيف layer style فوق الخريطة.

ما يظهر على الخريطة ليس GeoJSON كامل، بل vector tiles صغيرة محسوبة حسب:

- مكان الخريطة.
- مستوى الزوم.
- التايل المطلوب.

## Summary

المسار الكامل:

```text
Upload
→ Verify GCS resumable upload is committed
→ Detect vector source
→ Extract metadata
→ Convert to GeoParquet
→ Add bbox and zoom runtime columns
→ Build Yosegi-style zoom pyramid
→ Split into Parquet parts
→ Save explicit runtime metadata and per-part bbox index
→ Mark asset ready
→ Frontend requests DuckDB tile access
→ MapLibre requests z/x/y tiles
→ Backend selects zoom band and spatially relevant parquet parts
→ DuckDB reads Parquet and generates MVT
→ Cache stores tile result
→ MapLibre renders the layer
```

## Current Performance Note

الـ workflow الحالي يعمل، لكن للوصول إلى أداء production-grade مع ملفات كبيرة جدا نحتاج الاستمرار في تحسين:

- تقليل features في low/mid zooms.
- تبسيط geometry حسب zoom band.
- اختيار أجزاء parquet جغرافيا بناء على bbox.
- مراقبة tile size و query time.

هذه التحسينات تقلل الضغط على DuckDB والـ Backend أثناء الرندر.
