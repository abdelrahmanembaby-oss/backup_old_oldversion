# DuckDB + Yosegi Vector Tiles Plan

## الهدف

نضيف مسار عرض Vector Tiles ديناميكي يعتمد على DuckDB + GeoParquet/Yosegi، مع الحفاظ على إمكانية تشغيل مسار PMTiles كـ engine منفصل عند اختياره من الإعدادات. الهدف هو تشغيل cloud-optimized GeoParquet بكفاءة عالية وبتكلفة منخفضة، بدون fallback صامت يخفي أخطاء DuckDB.

## الوضع الحالي في GriidAi

البرنامج الحالي يعالج ملفات الـ vector بهذا الشكل:

1. مصدر vector مثل GeoJSON/Shapefile/GeoParquet يدخل preprocessing.
2. `conversion.py` يحوله إلى GeoParquet canonical.
3. `pipeline.py` يسجل GeoParquet كـ data artifact.
4. `tiling.py` يولد PMTiles باستخدام tippecanoe.
5. `visualizations.py` يرجع tile access من نوع `pmtiles`.
6. الـ frontend في `useVectorTileSource.ts` يطلب `type=pmtiles` ويعرض `pmtiles://signed-gcs-url`.

بالتالي الموجود حاليا هو:

- GeoParquet للتحليل والـ DuckDB queries.
- PMTiles للعرض على الخريطة.

الخطة الجديدة لا تستبدل PMTiles بشكل عشوائي. التنفيذ الصحيح هو وجود engine contract واضح: إما PMTiles أو DuckDB. الـ engine المختار من الإعدادات هو المسار الوحيد المسؤول عن العرض في هذا التشغيل.

## القرار المعماري

ننفذ DuckDB/Yosegi وPMTiles كمسارين منفصلين controlled by config:

- `VECTOR_TILE_ENGINE=duckdb` يعني DuckDB فقط.
- `VECTOR_TILE_ENGINE=pmtiles` يعني PMTiles فقط.
- ممنوع fallback تلقائي من DuckDB إلى PMTiles في production.
- إذا كان DuckDB هو engine المختار، يجب أن تكون DuckDB/Yosegi artifacts جاهزة قبل اعتبار الـ asset ready.
- إذا فشل DuckDB self-test أو tile runtime، يتم إظهار failure واضح في logs/health/status بدلا من عرض PMTiles بصمت.
- يمكن إضافة `dual_write` لاحقا للتجارب فقط، بحيث نولد artifact للمسارين ونقارن الأداء، لكن runtime يظل محددا بوضوح.

Config مقترح:

```env
VECTOR_TILE_ENGINE=duckdb
VECTOR_TILE_DUCKDB_ENABLED=true
VECTOR_TILE_PMTILES_ENABLED=false
VECTOR_TILE_DUAL_WRITE=false
VECTOR_TILE_DUCKDB_CACHE_TTL_SECONDS=3600
VECTOR_TILE_DUCKDB_L1_TTL_SECONDS=10
VECTOR_TILE_DUCKDB_LOCK_TIMEOUT_SECONDS=5
VECTOR_TILE_DUCKDB_EMPTY_TILE_MODE=empty_mvt
VECTOR_TILE_CACHE_SCHEMA_VERSION=v1
```

Validation rules:

```text
VECTOR_TILE_ENGINE=duckdb  => DUCKDB=true,  PMTILES=false
VECTOR_TILE_ENGINE=pmtiles => DUCKDB=false, PMTILES=true
VECTOR_TILE_DUAL_WRITE=true مسموح فقط في development/staging لاختبار المقارنة.
```

## Tile Version And Readiness Contract

### Source Of Truth

`tile_version` مصدره الوحيد هو `asset.metadata_["tile_runtime"]["tile_version"]`.

قواعده:

- يبدأ من `1` عند أول preprocessing ناجح ينتج tile runtime artifact.
- يزيد فقط بعد نجاح كتابة كل artifacts، ونجاح validation، وتسجيل `asset_file` الخاص بالـ runtime.
- `yosegi_hints.json` و`asset_file.metadata_` يحتفظان بنسخة mirror من نفس القيمة، لكنهما ليسا source of truth.
- `get_tile_access` يقرأ القيمة من `asset.metadata_` فقط.
- Redis keys والـ frontend URL يستخدمان نفس القيمة من `get_tile_access`.

شكل metadata المقترح:

```json
{
  "tile_runtime": {
    "engine": "duckdb",
    "status": "ready",
    "tile_version": 3,
    "artifact_file_id": "...",
    "hints_path": "sessions/.../duckdb_tiles/yosegi_hints.json",
    "cache_schema_version": "v1",
    "last_built_at": "2026-05-26T00:00:00Z",
    "validation": {
      "non_null_pruning_columns": true,
      "explicit_paths_only": true,
      "duckdb_spatial_checked": true
    }
  }
}
```

### Readiness States

`asset.status` يظل يعبر عن lifecycle العام. داخل metadata نضيف `tile_runtime.status` لتفاصيل العرض:

- `not_started`: لا يوجد tile runtime artifact بعد.
- `building`: preprocessing يكتب DuckDB/Yosegi artifacts.
- `validating`: artifacts مكتوبة ويتم التحقق منها.
- `ready`: `get_tile_access` يمكنه إصدار DuckDB tile URL.
- `failed`: asset انتهى بفشل في tile runtime، مع `error_code` و`message`.

في `VECTOR_TILE_ENGINE=duckdb` لا ينتقل الـ asset إلى ready للعرض إلا إذا `tile_runtime.status=ready`.

### Access Vs Tile Endpoint Contract

`get_tile_access` هو بوابة الجاهزية:

- لو engine هو `duckdb` والـ runtime جاهز: يرجع URL يحتوي `tile_version`.
- لو engine هو `duckdb` والـ runtime غير جاهز: يرجع `409 DuckDB tiles not ready`.
- لو engine هو `pmtiles`: يرجع PMTiles URL فقط.

Tile endpoint نفسه:

- يرجع `200 OK` للتايل الفارغ أو الممتلئ عندما تكون النسخة صحيحة والـ artifact جاهز.
- يرجع `404` لو `asset_id` أو `tile_version` غير موجودين أو النسخة قديمة.
- يرجع `409` فقط لو تم استدعاؤه مباشرة قبل readiness رغم أن `get_tile_access` كان يجب أن يمنع ذلك.
- لا يرجع `204`.

## Storage And Preprocessing

### GeoParquet Engine

الكتابة تظل في preprocessing فقط:

- أولوية: `ogr2ogr -f Parquet` عند توفر Parquet driver.
- fallback: `geopandas.to_parquet()` + PyArrow.
- القراءة في runtime تكون عبر DuckDB `read_parquet()` فقط.

الموجود حاليا في `conversion.py` قريب من المطلوب:

- `COMPRESSION=ZSTD`
- `COMPRESSION_LEVEL=1`
- `ROW_GROUP_SIZE=50000`
- `WRITE_COVERING_BBOX=YES`
- `SORT_BY_BBOX=YES`

### Yosegi/COGP Artifact

عند اختيار `VECTOR_TILE_ENGINE=duckdb` نضيف artifact خاص بالـ DuckDB runtime بجانب GeoParquet data artifact. لا نولد PMTiles في هذا الوضع إلا إذا كان `VECTOR_TILE_DUAL_WRITE=true` في بيئة اختبار.

- `file_format`: `duckdb_geoparquet` أو `yosegi_geoparquet`
- `purpose`: `tile_runtime`
- metadata file: `yosegi_hints.json`

المخرجات المقترحة:

```text
asset/
  data/
    layer.parquet
  duckdb_tiles/
    yosegi_hints.json
    zoom_band=low_intro/part_0000.parquet
    zoom_band=mid_intro/part_0000.parquet
    zoom_band=high_intro/part_0000.parquet
```

### Storage-Saving Intro Pyramid

الـ runtime layout الحالي هو `intro_zoom_pyramid`.

الفكرة الأساسية: لا نكرر نفس الـ feature في كل band. كل feature يتخزن مرة واحدة فقط في أول zoom band يظهر فيه:

- `low_intro`: features التي تبدأ في low zoom.
- `mid_intro`: features التي تبدأ في mid zoom.
- `high_intro`: features التي تبدأ في high zoom.

وقت القراءة، DuckDB يقرأ تراكمي حسب الزوم:

```text
low zoom  -> low_intro فقط
mid zoom  -> low_intro + mid_intro
high zoom -> low_intro + mid_intro + high_intro
```

وبعد اختيار الملفات، يظل الاستعلام يطبق:

```sql
min_zoom <= z
AND max_zoom >= z
AND bbox_xmin <= tile_xmax
AND bbox_xmax >= tile_xmin
AND bbox_ymin <= tile_ymax
AND bbox_ymax >= tile_ymin
```

كده نكسب حاجتين مع بعض:

- التخزين لا يتضاعف بسبب نسخ نفس الداتا في low/mid/high.
- المستخدم عند high zoom يرى low + mid + high داخل الـ bbox، مش high فقط.

كل runtime file يحمل `tile_version` في metadata، ومسار DuckDB لا يقرأ إلا ملفات الـ `tile_version` الحالي حتى لو قاعدة البيانات محتفظة بسجلات runtime قديمة كـ history.

## Global Zoom Schema Policy

نضيف سياسة ظهور مبنية على الأنماط العالمية الشائعة في Mapbox Streets وOpenMapTiles وOverture Cartography.

الهدف ليس نسخ style بعينه، بل توفير defaults منطقية لـ `min_zoom` و`max_zoom` وظهور الـ classes حسب أهميتها.

تمت إضافة policy في:

```text
app/services/gis/vector/zoom_policy.py
```

وتدخل حاليا في metadata تحت:

```json
{
  "tile_zoom_policy": {
    "profile": "road",
    "min_zoom": 3,
    "max_zoom": 16,
    "class_min_zoom": {}
  }
}
```

الـ profiles الأساسية:

| Profile | Min zoom | Notes |
| --- | ---: | --- |
| water | 0 | البحار والمياه الكبيرة من أول الخريطة، waterways من z7 تقريبا |
| boundary | 0 | حدود الدول من z0، المستويات الإدارية الأقل تظهر تدريجيا |
| place | 0 | المدن والدول حسب rank/class |
| road | 3 | الطرق الرئيسية من z3، residential/service/path لاحقا |
| landuse | 5 | landuse/landcover من z5، مع تأخير المساحات الصغيرة |
| poi | 5 | POIs المهمة بدري، العادية من z14، الكل قرب z17 |
| aeroway | 9 | المطارات والمدارج من z8/z9 |
| rail | 8 | rail/transit من mid zoom |
| building | 13 | المباني من z13، العناوين/house numbers من z16 |
| address | 16 | العناوين وأرقام المباني تظهر متأخر بسبب الكثافة |

تفصيل الطرق:

```text
motorway z3
trunk z4
primary z5
secondary z7
tertiary z9
minor/residential z12
service/track/path z14
footway/cycleway/steps z15
```

تفصيل المباني:

```text
building/building_part z13
address/housenumber z16
```

تفصيل POI:

```text
airport z8
station z11
hospital/university/attraction z12
school/bus z13
shop z14
cafe/restaurant/bar z15
atm z16
```

في مرحلة Yosegi/DuckDB، هذه السياسة ستستخدم لاشتقاق `min_zoom` و`max_zoom` لكل feature. لو يوجد عمود `class` أو `rank` أو `admin_level` أو `area`، نستخدمه لتحسين الظهور. لو لا يوجد، نستخدم profile-level default.

### Zoom Derivation Algorithm

نستخدم خوارزمية deterministic واحدة في preprocessing، ونسجل اسمها وإصدارها في metadata:

```json
{
  "zoom_policy_version": "global-webmap-v1"
}
```

القواعد:

1. نحدد profile من `tile_zoom_policy.profile`.
2. `max_zoom` الافتراضي يأتي من profile.
3. لو يوجد `class_column` وتوجد قيمة داخل `class_min_zoom`: نستخدم قيمة الـ class.
4. لو profile هو `boundary` ويوجد `admin_level`: نستخدم `admin_level` كـ class lookup.
5. لو يوجد `rank`: كلما كان rank أعلى أهمية يظهر أبكر. القاعدة المقترحة: `min_zoom = max(profile.min_zoom, min(profile.high_zoom, profile.min_zoom + floor((rank - 1) / 2)))`.
6. لو يوجد `area` للـ polygons: نحسب quantiles داخل نفس layer. أكبر 10% تظهر عند `profile.min_zoom`، التالي 40% عند `profile.mid_zoom`، والباقي عند `profile.high_zoom`.
7. لو لا يوجد أي signal صالح: كل features تأخذ `profile.min_zoom`.
8. النتيجة النهائية تقيد داخل `0..17`، و`min_zoom <= max_zoom`.

الأولوية عند تعارض signals:

```text
class/admin_level > rank > area quantile > profile default
```

الهدف من القاعدة أنها ثابتة وقابلة للاختبار، وليست style-dependent.

### Columns Contract

Yosegi الأصلي يستخدم غالبا:

- `bbox` كـ STRUCT
- `zoomlevel`

الـ SQL في GriidAi سيكون أبسط وأكثر استقرارا لو استخدمنا flat columns:

- `bbox_xmin`
- `bbox_ymin`
- `bbox_xmax`
- `bbox_ymax`
- `min_zoom`
- `max_zoom`
- `layer_name`
- `griidai_fid`

لذلك نضيف adapter بعد Yosegi أو أثناء preprocessing يقوم بتسطيح `bbox` واشتقاق zoom columns.

### NOT NULL Guarantee

Parquet لا يفرض constraints مثل قاعدة البيانات، لذلك نطبق الضمان في pipeline:

1. نكتب القيم المطلوبة بدون nulls.
2. نشغل validation query بعد الكتابة:

```sql
SELECT count(*)
FROM read_parquet($paths)
WHERE bbox_xmin IS NULL
   OR bbox_ymin IS NULL
   OR bbox_xmax IS NULL
   OR bbox_ymax IS NULL
   OR min_zoom IS NULL
   OR max_zoom IS NULL
   OR layer_name IS NULL;
```

3. لو النتيجة أكبر من صفر، يفشل preprocessing.
4. نحفظ نتيجة validation في metadata.

## File Discovery

لا نستخدم wildcards في runtime.

بدلا من:

```sql
read_parquet('gs://bucket/asset/zoom_band=low/part_*.parquet')
```

نقرأ explicit paths من `yosegi_hints.json`:

```sql
read_parquet([
  'gs://bucket/asset/zoom_band=low/part_0000.parquet',
  'gs://bucket/asset/zoom_band=low/part_0001.parquet'
])
```

`yosegi_hints.json` يحتوي:

```json
{
  "version": 1,
  "asset_id": "...",
  "tile_version": 1,
  "crs": "EPSG:4326",
  "geometry_column": "geometry",
  "paths_by_zoom_band": {
    "low": [],
    "mid": [],
    "high": []
  },
  "columns": {
    "bbox": ["bbox_xmin", "bbox_ymin", "bbox_xmax", "bbox_ymax"],
    "zoom": ["min_zoom", "max_zoom"],
    "fid": "griidai_fid",
    "layer": "layer_name"
  },
  "attributes_whitelist": [],
  "cache_schema_version": "v1",
  "zoom_policy_version": "global-webmap-v1"
}
```

## DuckDB Tile Runtime

### Endpoint

نضيف endpoint جديد:

```text
GET /api/v1/tiles/duckdb/{asset_id}/{tile_version}/{z}/{x}/{y}.pbf
```

عند وجود access صالح ونسخة صحيحة، يرجع:

```http
200 OK
Content-Type: application/vnd.mapbox-vector-tile
Cache-Control: public, max-age=3600
```

وفي حالات عدم الجاهزية أو النسخ القديمة:

```http
404 Not Found            # asset أو tile_version غير موجودين أو قديمين
409 Conflict             # runtime غير جاهز إذا تم استدعاء endpoint مباشرة قبل get_tile_access
500 Internal Server Error # خطأ runtime حقيقي يجب أن يظهر ولا يتحول إلى PMTiles
```

### Tile SQL

الاستعلام يستخدم:

- bbox 4326 للـ pruning.
- `BOX_2D` envelope 3857 لـ `ST_AsMVTGeom`.
- `ST_Transform` من 4326 إلى 3857.
- dynamic buffer حسب zoom.
- attribute whitelist.

شكل SQL:

```sql
WITH tile_features AS (
    SELECT
        ST_AsMVTGeom(
            ST_Transform($geom_expression, 'EPSG:4326', 'EPSG:3857'),
            ST_MakeBox2D(
                ST_Point($tile_xmin_3857, $tile_ymin_3857),
                ST_Point($tile_xmax_3857, $tile_ymax_3857)
            ),
            4096,
            $dynamic_buffer,
            true
        ) AS geom,
        layer_name,
        griidai_fid AS feature_id,
        $attribute_projections
    FROM read_parquet($explicit_parquet_paths)
    WHERE min_zoom <= $current_zoom
      AND max_zoom >= $current_zoom
      AND bbox_xmin <= $tile_xmax_4326
      AND bbox_xmax >= $tile_xmin_4326
      AND bbox_ymin <= $tile_ymax_4326
      AND bbox_ymax >= $tile_ymin_4326
)
SELECT ST_AsMVT(tile_features.*, layer_name)
FROM tile_features
WHERE geom IS NOT NULL
GROUP BY layer_name;
```

### Geometry Expression

نستخدم `duckdb_service.get_geometry_expression(metadata)`:

- GEOMETRY: يستخدم العمود مباشرة.
- BLOB/VARBINARY: `ST_GeomFromWKB(geometry)`.
- VARCHAR: `ST_GeomFromText(geometry)`.

### Dynamic Buffer

```text
z0-8:   256
z9-12:  128
z13+:    64
extent: 4096
clip: true
```

### Attributes

نقرأ فقط:

- geometry column
- bbox columns
- zoom columns
- `layer_name`
- `griidai_fid`
- whitelisted attributes

لو لا توجد whitelist:

- نقرأ schema.
- نستبعد system columns.
- نقص النصوص الطويلة:

```sql
LEFT(column_name, 250) AS column_name
```

## Caching And Resilience

### Cache Key Contract

مفتاح Redis/L1 cache يجب أن يحتوي كل ما يغير bytes الناتجة:

```text
vtile:{engine}:{asset_id}:{tile_version}:{cache_schema_version}:{style_hash}:{z}:{x}:{y}
```

القواعد:

- `engine` يساوي `duckdb` أو `pmtiles`.
- `tile_version` يكسر الكاش بعد أي preprocessing جديد.
- `cache_schema_version` يكسر الكاش عند تغيير SQL contract أو MVT encoding.
- `style_hash` يمثل attribute whitelist والـ render-relevant options. إذا لا يوجد style خاص نستخدم `default`.
- لا نستخدم GCS path في المفتاح حتى لا يتغير المفتاح عند إعادة تنظيم التخزين لنفس النسخة.

### Backend Load

الحل:

- Redis cache للـ MVT bytes.
- L1 in-memory TTL cache للـ hot tiles لمدة قصيرة.
- `asyncio.Lock` لكل tile key.
- lock timeout = 5 ثواني.
- عند timeout: نحسب مباشرة ونتجاوز cache write.
- rate/concurrency limit للـ endpoint.
- لا يوجد PMTiles fallback في DuckDB engine.
- إذا لم تكن DuckDB artifacts جاهزة، يرجع tile access أو tile endpoint حالة واضحة مثل `409 DuckDB tiles not ready`.

### Redis Failure

لو Redis وقع:

1. نعمل catch للخطأ.
2. نحسب من DuckDB مباشرة.
3. نستخدم L1 TTL cache لمدة 10 ثواني.
4. نسجل `cache_status=redis_unavailable_l1`.

هذا fallback داخل DuckDB runtime نفسه، وليس fallback إلى PMTiles.

### GCS HTTPFS Latency

الحل:

- explicit paths بدل wildcards.
- partitioning حسب zoom band.
- row group size ثابت 50,000.
- bbox/zoom pruning.
- قراءة الأعمدة المطلوبة فقط.
- Redis caching لتقليل طلبات GCS.
- إعداد DuckDB/GCS عند startup.

## Auth And Tile Access

DuckDB tiles لا تكون public مباشرة. المسار يتبع نفس فكرة `get_tile_access` الحالية:

- المستخدم يطلب `/visualizations/tiles/access?type=duckdb&asset_id=...`.
- backend يتحقق من session ownership.
- backend يرجع URL يحتوي `tile_version` وtoken قصير العمر.
- tile endpoint يقبل token في query param أو header `X-API-Key`.
- token يربط `asset_id`, `session_id`, `tile_version`, `engine`, وexpiry.
- CDN/browser caching مسموح فقط لأن URL يحتوي `tile_version` وtoken قصير العمر. Redis server-side cache لا يعتمد على token في المفتاح.

الـ token لا يدخل في Redis cache key، لأن auth يحدث قبل قراءة الكاش.

### DuckDB Spatial Capability Check

عند startup نضيف self-test:

```sql
INSTALL spatial;
LOAD spatial;
SELECT ST_AsMVTGeom(
  ST_GeomFromText('POINT (0 0)'),
  ST_MakeBox2D(ST_Point(-1, -1), ST_Point(1, 1)),
  4096,
  64,
  true
);
```

لو فشل:

- إذا `VECTOR_TILE_ENGINE=duckdb`: الخدمة تعتبر غير جاهزة، ونظهر failure في health/readiness.
- إذا `VECTOR_TILE_ENGINE=pmtiles`: لا يؤثر فشل DuckDB self-test على PMTiles.
- لا يتم التحويل تلقائيا إلى PMTiles في وضع DuckDB.

### Empty Tile

لا نرجع `204`.

نختبر ونثبت أحد الخيارين:

- `b""`
- empty valid MVT protobuf

الافتراضي المقترح:

```env
VECTOR_TILE_DUCKDB_EMPTY_TILE_MODE=empty_mvt
```

مع browser test على MapLibre للتأكد من عدم وجود console errors أو stale tiles.

## Frontend Contract

الـ frontend يلتزم بالـ engine المختار من backend.

`useVectorTileSource.ts` يتغير لاحقا إلى:

- يطلب `type=duckdb` عندما يكون `VECTOR_TILE_ENGINE=duckdb`.
- يطلب `type=pmtiles` عندما يكون `VECTOR_TILE_ENGINE=pmtiles`.
- لا يعمل fallback تلقائي بين المسارين في production.
- إذا DuckDB غير جاهز، تظهر حالة processing/error واضحة للمستخدم بدلا من عرض PMTiles بديل بصمت.
- frontend لا يبني URL بنفسه. يستخدم URL الجاهز من `get_tile_access`.
- عند `409` من `get_tile_access`: يعرض حالة processing/not ready ويعيد المحاولة بالـ polling الحالي.

URL الجديد:

```text
/api/v1/tiles/duckdb/{asset_id}/{tile_version}/{z}/{x}/{y}.pbf
```

`tile_version` يزيد بعد أي preprocessing جديد، لكسر cache في browser/CDN/Redis.

## Observability

نسجل لكل tile request:

- `asset_id`
- `tile_version`
- `z/x/y`
- `cache_status`: `hit_l1`, `hit_l2`, `miss`, `redis_unavailable_l1`
- `duckdb_query_time_ms`
- `tile_size_bytes`
- `row_groups_eliminated_ratio` إن أمكن تقديره
- `parquet_paths_count`
- `attributes_count`
- `engine`: `duckdb` أو `pmtiles`
- `runtime_status`: `ready`, `not_ready`, `error`
- `style_hash`
- `cache_schema_version`
- `auth_status`: `ok`, `missing`, `expired`, `denied`
- `error_code` عند الفشل

## Diagnostics And Failure Logs

أي failure في DuckDB/Yosegi path لازم يطلع log واضح يشرح السبب والسياق وخطوة الإصلاح المحتملة. ممنوع log عام مثل `Tile failed` فقط.

### Logging Principles

- كل log يحمل `trace_id`, `asset_id`, `session_id`, `engine`, و`tile_version` إذا كانت متاحة.
- كل failure يحمل `error_code` ثابت قابل للبحث.
- كل failure يحمل `phase`: `config`, `preprocessing`, `validation`, `tile_access`, `tile_runtime`, `cache`, `auth`, `gcs`, `duckdb`.
- كل failure يحمل `action_hint` مختصر يشرح أين نبدأ التشخيص.
- لا نسجل tokens أو signed URLs كاملة أو أسرار GCS.
- في production لا نرجع التفاصيل الحساسة للمستخدم، لكن نسجلها داخليا.

### Required Error Codes

```text
CONFIG_INVALID_ENGINE
CONFIG_ENGINE_CONFLICT
DUCKDB_SPATIAL_UNAVAILABLE
YOSEGI_ARTIFACT_MISSING
YOSEGI_HINTS_INVALID
TILE_RUNTIME_NOT_READY
TILE_VERSION_MISMATCH
TILE_VERSION_STALE
PRUNING_COLUMNS_NULL
EXPLICIT_PATHS_EMPTY
GCS_AUTH_FAILED
GCS_OBJECT_NOT_FOUND
GCS_READ_TIMEOUT
DUCKDB_QUERY_FAILED
DUCKDB_MVT_FUNCTION_MISSING
EMPTY_TILE_ENCODING_FAILED
CACHE_REDIS_UNAVAILABLE
CACHE_LOCK_TIMEOUT
AUTH_TILE_TOKEN_MISSING
AUTH_TILE_TOKEN_EXPIRED
AUTH_TILE_TOKEN_SCOPE_MISMATCH
```

### Preprocessing Logs

عند بناء DuckDB/Yosegi artifacts نسجل:

- بداية preprocessing مع `asset_id`, `source_format`, `engine`, `feature_count_estimate`.
- نتيجة اختيار zoom policy مع `profile`, `zoom_policy_version`, والأعمدة المستخدمة مثل `class`, `rank`, `area`.
- paths الناتجة وعدد files لكل zoom band بدون طباعة signed URLs.
- نتيجة validation: عدد الصفوف، عدد row groups، null counts لأعمدة pruning، وعدد explicit paths.
- تحديث `tile_version` وقيمة `tile_runtime.status`.

مثال structured log:

```json
{
  "event": "duckdb_tiles_validation_failed",
  "phase": "validation",
  "error_code": "PRUNING_COLUMNS_NULL",
  "asset_id": "...",
  "tile_version": 3,
  "null_counts": {
    "bbox_xmin": 12,
    "min_zoom": 0,
    "layer_name": 0
  },
  "action_hint": "Rebuild Yosegi artifact and verify bbox adapter before registering tile runtime."
}
```

### Tile Access Logs

عند `/visualizations/tiles/access` نسجل:

- engine المختار من config.
- هل `tile_runtime.status=ready` أم لا.
- سبب `409` لو asset غير جاهز.
- `tile_version` و`artifact_file_id` عند النجاح.

مثال:

```json
{
  "event": "duckdb_tile_access_denied",
  "phase": "tile_access",
  "error_code": "TILE_RUNTIME_NOT_READY",
  "asset_id": "...",
  "runtime_status": "validating",
  "action_hint": "Wait for preprocessing completion or inspect preprocessing task logs."
}
```

### Tile Runtime Logs

عند `/tiles/duckdb/...pbf` نسجل:

- `z/x/y`, `tile_version`, `style_hash`, `cache_schema_version`.
- `cache_status`.
- عدد parquet paths المستخدمة.
- query time وtile size.
- عند الفشل: SQL phase، DuckDB error class، وsanitized query fingerprint وليس SQL كامل لو فيه بيانات حساسة.

مثال:

```json
{
  "event": "duckdb_tile_query_failed",
  "phase": "tile_runtime",
  "error_code": "DUCKDB_QUERY_FAILED",
  "asset_id": "...",
  "tile_version": 3,
  "z": 12,
  "x": 2301,
  "y": 1532,
  "parquet_paths_count": 4,
  "cache_status": "miss",
  "duckdb_error": "Catalog Error: Scalar Function with name st_asmvt does not exist",
  "action_hint": "Check DuckDB spatial extension startup self-test and installed extension version."
}
```

### Cache Logs

الكاش يسجل بدون إزعاج زائد:

- `hit_l1`, `hit_l2`, `miss` كمقاييس عادية.
- Redis outage مرة واحدة لكل window زمني لتجنب log spam.
- `CACHE_LOCK_TIMEOUT` عند انتهاء lock timeout مع `tile_key_hash` وليس المفتاح الكامل إذا احتوى أي معلومات حساسة.

### User-Facing Errors

الـ frontend يحصل على رسالة مختصرة وآمنة:

```json
{
  "error_code": "TILE_RUNTIME_NOT_READY",
  "message": "Vector tiles are still being prepared.",
  "retryable": true
}
```

التفاصيل الكاملة تكون في backend logs بنفس `trace_id`.

## Execution Phases

### Phase 0: Safety And Capability

- إضافة config flags.
- إضافة DuckDB spatial self-test.
- إضافة engine validation rules.
- تعريف `tile_version` و`tile_runtime.status` في metadata contract.
- تعريف auth token contract وcache key contract.
- تعريف error codes والـ structured logging contract.
- التأكد أن كل engine يعمل مستقلا بدون fallback صامت.
- لا يوجد frontend change في هذه المرحلة.

### Phase 1: Preprocessing Artifacts

- إضافة Yosegi/COGP preprocessing artifact.
- كتابة `yosegi_hints.json`.
- تطبيق zoom derivation algorithm.
- validation للـ bbox/zoom/layer non-null.
- تحديث `asset.metadata_["tile_runtime"]` بشكل atomic بعد نجاح كل validation.
- تسجيل artifact في DB.
- عدم تغيير العرض الحالي.

### Phase 2: DuckDB MVT Service

- بناء service يولد MVT من explicit parquet paths.
- dynamic buffer.
- geometry expression resolution.
- attribute whitelist.
- empty tile behavior.
- unit tests للـ SQL generation.

### Phase 3: Cache And Resilience

- Redis tile cache.
- L1 TTL cache.
- per-tile lock.
- Redis outage handling داخل DuckDB runtime.
- observability logs وdiagnostic failure logs.

### Phase 4: Backend Tile Access

- دعم `type=duckdb` في `/visualizations/tiles/access`.
- `get_tile_access` يحترم `VECTOR_TILE_ENGINE`.
- عند `duckdb`: يرجع DuckDB URL فقط إذا artifact جاهز، وإلا `409 DuckDB tiles not ready`.
- عند `pmtiles`: يرجع PMTiles URL فقط.
- إصدار token قصير العمر مربوط بـ `asset_id`, `session_id`, `tile_version`, و`engine`.
- استخدام `tile_version` من `asset.metadata_["tile_runtime"]` فقط.

### Phase 5: Frontend Wiring

- تعديل `useVectorTileSource.ts`.
- دعم URL عادي للـ vector tiles بجانب `pmtiles://`.
- قراءة engine من backend أو config response.
- لا fallback تلقائي بين engines في production.
- Playwright/Browser verification على session حقيقية.

### Phase 6: Production Hardening

- performance test على assets صغيرة ومتوسطة وكبيرة.
- test Redis outage.
- test empty tile.
- test CRS shift ضد PMTiles reference.
- load test للـ hot tiles.

## Verification Plan

1. CRS transformation test:
   - نفس bbox/tile يظهر بدون shift مقارنة بـ PMTiles.

2. Empty tile test:
   - يرجع 200 ومحتوى empty آمن لـ MapLibre.

3. Redis outage test:
   - endpoint يظل يعمل من DuckDB + L1 cache بدون Redis.

4. GCS explicit paths test:
   - لا توجد wildcards في runtime query.

5. Cache stampede test:
   - 100 طلب لنفس tile ينتج عنها query واحدة أو عدد محدود جدا.

6. Engine contract test:
   - `duckdb` mode لا يرجع PMTiles أبدا.
   - `pmtiles` mode لا يرجع DuckDB tiles أبدا.
   - لو DuckDB غير جاهز، تظهر status/error واضحة بدون fallback صامت.

7. Tile version consistency test:
   - `asset.metadata_`, `yosegi_hints.json`, `get_tile_access`, وRedis key يستخدمون نفس `tile_version`.

8. Auth test:
   - tile endpoint يرفض token ناقص أو منتهي أو لنسخة مختلفة.

9. Zoom derivation test:
   - roads/buildings/addresses/places تنتج `min_zoom` مطابق للـ policy.

10. Diagnostic logging test:
   - كل failure path يرجع `error_code` ثابت ويسجل `phase`, `asset_id`, `tile_version`, و`action_hint`.

## الخلاصة

الخطة قابلة للتنفيذ، لكن كمسارين منفصلين بعقد واضح:

1. PMTiles يظل engine متاحا عند اختياره.
2. DuckDB/Yosegi يصبح engine مستقل عند اختياره.
3. نثبت preprocessing والـ hints أولا.
4. بعدها نضيف endpoint ونختبره.
5. ثم نربط frontend بالـ engine المختار.

بهذا الشكل نكسب Cloud-Optimized GeoParquet dynamic tiles مع وضوح كامل: لا نخفي أخطاء DuckDB خلف PMTiles، ونحافظ على PMTiles كاختيار منفصل عند الحاجة.
