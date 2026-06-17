"""Benchmark the DuckDB vector tile runtime on synthetic vector datasets.

The benchmark measures the same core path used by uploaded vector assets:

1. write a source GeoParquet file,
2. build the canonical partitioned GeoParquet runtime,
3. run representative DuckDB tile queries against selected parts.

Run from the backend repo root:

    python scripts/perf/vector_tile_runtime_benchmark.py --medium-features 50000 --large-features 150000
"""

from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import sys
import tempfile
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


SCRIPT_PATH = Path(__file__).resolve()
PROJECT_ROOT = SCRIPT_PATH.parents[2] if len(SCRIPT_PATH.parents) >= 3 else Path.cwd()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Benchmark GriidAi DuckDB vector tile runtime.")
    parser.add_argument("--medium-features", type=int, default=50_000)
    parser.add_argument("--large-features", type=int, default=150_000)
    parser.add_argument("--geometry", choices=["lines", "points"], default="lines")
    parser.add_argument("--out-dir", type=Path, default=None)
    parser.add_argument("--keep", action="store_true", help="Keep generated benchmark files.")
    parser.add_argument("--skip-large", action="store_true")
    parser.add_argument("--tile-samples", type=int, default=8)
    parser.add_argument("--force-partitioned", action="store_true", default=True)
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON only.")
    return parser.parse_args()


ARGS = _parse_args()

if ARGS.force_partitioned:
    os.environ["VECTOR_TILE_STORAGE_LAYOUT"] = "canonical_partitioned_geoparquet"
    os.environ["VECTOR_TILE_SINGLE_RUNTIME_MAX_BYTES"] = "1"
    os.environ["VECTOR_TILE_SINGLE_RUNTIME_MAX_FEATURES"] = "1"


import duckdb
import geopandas as gpd
from shapely.geometry import LineString, Point

from app.services.gis.vector.yosegi_runtime import build_duckdb_tile_runtime
from app.services.gis.vector.zoom_policy import infer_zoom_policy


@dataclass
class TileQueryResult:
    z: int
    x: int
    y: int
    selected_parts: int
    selected_bytes: int
    elapsed_ms: float
    feature_count: int
    tile_size_bytes: int


@dataclass
class BenchmarkResult:
    label: str
    feature_count: int
    source_size_bytes: int
    runtime_size_bytes: int
    runtime_part_count: int
    row_group_index_size_bytes: int
    build_ms: float
    write_source_ms: float
    zoom_policy: dict[str, Any]
    zoom_bands: list[dict[str, Any]]
    tile_queries: list[TileQueryResult]


def _format_bytes(value: object = None) -> str:
    bytes_value = float(value or 0)
    units = ["B", "KB", "MB", "GB", "TB"]
    unit_index = 0
    while bytes_value >= 1024 and unit_index < len(units) - 1:
        bytes_value /= 1024
        unit_index += 1
    return f"{bytes_value:.0f} {units[unit_index]}" if unit_index == 0 else f"{bytes_value:.2f} {units[unit_index]}"


def _make_dataset(feature_count: int, geometry_kind: str) -> gpd.GeoDataFrame:
    classes = [
        "motorway",
        "trunk",
        "primary",
        "secondary",
        "tertiary",
        "residential",
        "service",
        "path",
    ]
    cols = max(1, int(math.sqrt(feature_count)))
    rows = math.ceil(feature_count / cols)
    west, south = 31.0, 30.0
    width, height = 0.7, 0.55
    dx = width / max(cols, 1)
    dy = height / max(rows, 1)
    records: list[dict[str, Any]] = []
    geometries: list[Any] = []

    for idx in range(feature_count):
        col = idx % cols
        row = idx // cols
        x = west + col * dx
        y = south + row * dy
        road_class = classes[idx % len(classes)]
        records.append(
            {
                "name": f"benchmark_{idx}",
                "class": road_class,
                "rank": idx % 20,
                "speed_kph": 20 + (idx % 90),
            }
        )
        if geometry_kind == "points":
            geometries.append(Point(x, y))
        else:
            geometries.append(LineString([(x, y), (x + dx * 0.8, y + dy * 0.2)]))

    return gpd.GeoDataFrame(records, geometry=geometries, crs="EPSG:4326")


def _tile_for_lonlat(lon: float, lat: float, z: int) -> tuple[int, int]:
    lat_rad = math.radians(lat)
    n = 2.0**z
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(lat_rad)) / math.pi) / 2.0 * n)
    return x, y


def _tile_bbox_wgs84(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    n = 2.0**z
    west = x / n * 360.0 - 180.0
    east = (x + 1) / n * 360.0 - 180.0
    north = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    south = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    return west, south, east, north


def _mercator(lon: float, lat: float) -> tuple[float, float]:
    origin_shift = 20037508.342789244
    x = lon * origin_shift / 180.0
    lat = max(min(lat, 85.05112878), -85.05112878)
    y = math.log(math.tan((90.0 + lat) * math.pi / 360.0)) / (math.pi / 180.0)
    y = y * origin_shift / 180.0
    return x, y


def _tile_bbox_3857(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    west, south, east, north = _tile_bbox_wgs84(z, x, y)
    xmin, ymin = _mercator(west, south)
    xmax, ymax = _mercator(east, north)
    return xmin, ymin, xmax, ymax


def _intersects(a: list[float] | tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] <= b[2] and a[2] >= b[0] and a[1] <= b[3] and a[3] >= b[1]


def _sql_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def _read_parquet_sql(paths: list[Path]) -> str:
    path_list = ", ".join(_sql_literal(path.as_posix()) for path in paths)
    return f"read_parquet([{path_list}], union_by_name=true)"


def _geometry_expression(con: duckdb.DuckDBPyConnection, source_sql: str) -> str:
    rows = con.execute(f"DESCRIBE SELECT * FROM {source_sql} LIMIT 1").fetchall()
    geometry_type = "GEOMETRY"
    for name, type_name, *_ in rows:
        if str(name).lower() == "geometry":
            geometry_type = str(type_name).upper()
            break
    if "BLOB" in geometry_type or "BINARY" in geometry_type:
        return "ST_GeomFromWKB(geometry)"
    if "VARCHAR" in geometry_type or "TEXT" in geometry_type:
        return "ST_GeomFromText(geometry)"
    return "geometry"


def _load_spatial(con: duckdb.DuckDBPyConnection) -> None:
    try:
        con.execute("LOAD spatial")
    except Exception:
        con.execute("INSTALL spatial")
        con.execute("LOAD spatial")


def _select_parts(runtime_dir: Path, runtime_meta: dict[str, Any], z: int, bbox: tuple[float, float, float, float]) -> list[dict[str, Any]]:
    selected: list[dict[str, Any]] = []
    for band in runtime_meta.get("zoom_bands") or []:
        if not isinstance(band, dict):
            continue
        read_from = int(band.get("read_from_zoom", band.get("min_zoom", 0)))
        read_until = int(band.get("read_until_zoom", band.get("max_zoom", 22)))
        if z < read_from or z > read_until:
            continue
        for part in band.get("parts") or []:
            if not isinstance(part, dict):
                continue
            part_bbox = part.get("bbox")
            if isinstance(part_bbox, list) and len(part_bbox) == 4 and _intersects(part_bbox, bbox):
                selected.append({**part, "path": runtime_dir / str(part["relative_path"])})
    return selected


def _run_tile_query(
    con: duckdb.DuckDBPyConnection,
    runtime_dir: Path,
    runtime_meta: dict[str, Any],
    z: int,
    x: int,
    y: int,
) -> TileQueryResult:
    bbox4326 = _tile_bbox_wgs84(z, x, y)
    bbox3857 = _tile_bbox_3857(z, x, y)
    selected = _select_parts(runtime_dir, runtime_meta, z, bbox4326)
    if not selected:
        return TileQueryResult(z, x, y, 0, 0, 0.0, 0, 0)

    paths = [Path(part["path"]) for part in selected]
    source_sql = _read_parquet_sql(paths)
    geom_expr = _geometry_expression(con, source_sql)
    selected_bytes = sum(int(part.get("file_size_bytes") or 0) for part in selected)

    sql = f"""
    WITH tile_features AS (
        SELECT
            ST_AsMVTGeom(
                ST_Transform({geom_expr}, 'EPSG:4326', 'EPSG:3857', always_xy := true),
                ST_MakeBox2D(
                    ST_Point({bbox3857[0]}, {bbox3857[1]}),
                    ST_Point({bbox3857[2]}, {bbox3857[3]})
                ),
                4096,
                128,
                true
            ) AS geom,
            griidai_fid AS feature_id,
            name,
            class
        FROM {source_sql}
        WHERE min_zoom <= {z}
          AND max_zoom >= {z}
          AND bbox_xmin <= {bbox4326[2]}
          AND bbox_xmax >= {bbox4326[0]}
          AND bbox_ymin <= {bbox4326[3]}
          AND bbox_ymax >= {bbox4326[1]}
    )
    , stats AS (
        SELECT COUNT(*) AS feature_count
        FROM tile_features
        WHERE geom IS NOT NULL
    )
    , mvt_tile AS (
        SELECT ST_AsMVT(tile_features, 'roads_benchmark') AS mvt
        FROM tile_features
        WHERE geom IS NOT NULL
    )
    SELECT
        stats.feature_count,
        COALESCE(OCTET_LENGTH(mvt_tile.mvt), 0) AS tile_size_bytes
    FROM stats, mvt_tile
    """
    started = time.perf_counter()
    feature_count, tile_size_bytes = con.execute(sql).fetchone()
    elapsed_ms = (time.perf_counter() - started) * 1000.0
    return TileQueryResult(
        z=z,
        x=x,
        y=y,
        selected_parts=len(selected),
        selected_bytes=selected_bytes,
        elapsed_ms=elapsed_ms,
        feature_count=int(feature_count or 0),
        tile_size_bytes=int(tile_size_bytes or 0),
    )


def _benchmark_case(label: str, feature_count: int, base_dir: Path, geometry_kind: str, tile_samples: int) -> BenchmarkResult:
    case_dir = base_dir / label
    source_path = case_dir / "source.parquet"
    runtime_dir = case_dir / "runtime"
    case_dir.mkdir(parents=True, exist_ok=True)

    started = time.perf_counter()
    gdf = _make_dataset(feature_count, geometry_kind)
    gdf.to_parquet(source_path, index=False)
    write_source_ms = (time.perf_counter() - started) * 1000.0

    metadata = {
        "feature_count": feature_count,
        "geometry_types": ["Point"] if geometry_kind == "points" else ["LineString"],
        "schema": {"class": "string", "name": "string", "rank": "int", "speed_kph": "int"},
    }
    zoom_policy = infer_zoom_policy(layer_name="Roads Benchmark", metadata=metadata)

    started = time.perf_counter()
    specs, _hints_path, runtime_meta = build_duckdb_tile_runtime(
        source_parquet=source_path,
        output_dir=runtime_dir,
        layer_name="roads_benchmark",
        zoom_policy=zoom_policy,
    )
    build_ms = (time.perf_counter() - started) * 1000.0

    con = duckdb.connect()
    _load_spatial(con)

    west, south, east, north = gdf.total_bounds
    center_lon = (west + east) / 2.0
    center_lat = (south + north) / 2.0
    candidate_zooms = [
        int(zoom_policy.get("tile_min_zoom", 0)),
        int(zoom_policy.get("mid_zoom", 9)),
        int(zoom_policy.get("high_zoom", 13)),
        min(int(zoom_policy.get("tile_max_zoom", 20)), 16),
    ]
    unique_zooms = []
    for z in candidate_zooms:
        if z not in unique_zooms:
            unique_zooms.append(z)
    tile_queries: list[TileQueryResult] = []
    for z in unique_zooms[:tile_samples]:
        x, y = _tile_for_lonlat(center_lon, center_lat, z)
        tile_queries.append(_run_tile_query(con, runtime_dir, runtime_meta, z, x, y))
    con.close()

    row_group_index_size = 0
    row_group_index_path = runtime_meta.get("row_group_index_path")
    if row_group_index_path:
        index_path = runtime_dir / str(row_group_index_path)
        if index_path.exists():
            row_group_index_size = index_path.stat().st_size

    return BenchmarkResult(
        label=label,
        feature_count=feature_count,
        source_size_bytes=source_path.stat().st_size,
        runtime_size_bytes=sum(int(spec.get("file_size_bytes") or 0) for spec in specs),
        runtime_part_count=len(specs),
        row_group_index_size_bytes=row_group_index_size,
        build_ms=build_ms,
        write_source_ms=write_source_ms,
        zoom_policy=zoom_policy,
        zoom_bands=runtime_meta.get("zoom_bands") or [],
        tile_queries=tile_queries,
    )


def _print_results(results: list[BenchmarkResult]) -> None:
    for result in results:
        print(f"\n== {result.label} ==")
        print(f"features: {result.feature_count:,}")
        print(f"source: {_format_bytes(result.source_size_bytes)}")
        print(f"runtime parts: {result.runtime_part_count} / {_format_bytes(result.runtime_size_bytes)}")
        print(f"row group index: {_format_bytes(result.row_group_index_size_bytes)}")
        print(f"source write: {result.write_source_ms:.1f} ms")
        print(f"runtime build: {result.build_ms:.1f} ms")
        print(
            "policy: "
            f"{result.zoom_policy.get('profile')} "
            f"tile z{result.zoom_policy.get('tile_min_zoom')}-{result.zoom_policy.get('tile_max_zoom')} "
            f"render z{result.zoom_policy.get('render_min_zoom')}-{result.zoom_policy.get('render_max_zoom')}"
        )
        print("bands:")
        for band in result.zoom_bands:
            print(
                "  - "
                f"{band.get('logical_name', band.get('name'))}: "
                f"features={int(band.get('feature_count') or 0):,}, "
                f"parts={band.get('part_count')}, "
                f"size={_format_bytes(band.get('file_size_bytes'))}"
            )
        print("tile queries:")
        for query in result.tile_queries:
            print(
                "  - "
                f"z{query.z}/{query.x}/{query.y}: "
                f"{query.elapsed_ms:.1f} ms, "
                f"parts={query.selected_parts}, "
                f"read={_format_bytes(query.selected_bytes)}, "
                f"features={query.feature_count:,}, "
                f"mvt={_format_bytes(query.tile_size_bytes)}"
            )


def main() -> int:
    base_dir = ARGS.out_dir or Path(tempfile.mkdtemp(prefix="griidai_vector_tile_bench_"))
    results: list[BenchmarkResult] = []
    try:
        results.append(_benchmark_case("medium", ARGS.medium_features, base_dir, ARGS.geometry, ARGS.tile_samples))
        if not ARGS.skip_large:
            results.append(_benchmark_case("large", ARGS.large_features, base_dir, ARGS.geometry, ARGS.tile_samples))

        if ARGS.json:
            print(json.dumps([asdict(result) for result in results], indent=2))
        else:
            print(f"output_dir: {base_dir}")
            _print_results(results)
    finally:
        if not ARGS.keep and ARGS.out_dir is None:
            shutil.rmtree(base_dir, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
