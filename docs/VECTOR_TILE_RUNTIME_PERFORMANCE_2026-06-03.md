# Vector Tile Runtime Performance Report - 2026-06-03

## Scope

This report records a local Docker benchmark for the DuckDB + canonical partitioned GeoParquet vector tile runtime.

The benchmark uses synthetic road-like line datasets so the zoom policy engine can exercise the road hierarchy:

- `class = motorway/trunk/primary/secondary/tertiary/residential/service/path`
- EPSG:4326 source geometry
- canonical partitioned GeoParquet runtime
- single-copy intro bands: low, mid, high
- DuckDB MVT query path using `ST_AsMVTGeom` and `ST_AsMVT`

The generated files were temporary benchmark artifacts and were removed after the run.

## Environment

| Item | Value |
|---|---|
| Runtime | Docker container `griidai_fastapi_dev` |
| Python | 3.13.2 |
| Tile storage layout | `canonical_partitioned_geoparquet` |
| Geometry | LineString |
| Policy profile | `road` |
| Native tile zoom | z3-z20 |
| Render zoom | z3-z22 |
| Benchmark command | `/app/.venv/bin/python /tmp/vector_tile_runtime_benchmark.py --medium-features 50000 --large-features 150000 --tile-samples 4` |

## Medium Dataset

| Metric | Result |
|---|---:|
| Feature count | 50,000 |
| Source GeoParquet size | 998.19 KB |
| Runtime part count | 11 |
| Runtime parts total size | 698.69 KB |
| Row-group index size | 11.94 KB |
| Source write time | 629.6 ms |
| Runtime build time | 1,176.1 ms |

### Medium Bands

| Band | Features | Parts | Size |
|---|---:|---:|---:|
| low | 25,000 | 5 | 342.69 KB |
| mid | 12,500 | 3 | 177.98 KB |
| high | 12,500 | 3 | 178.03 KB |

### Medium Tile Queries

| Tile | Time | Parts | Bytes Read | Features | MVT Size |
|---|---:|---:|---:|---:|---:|
| z3/4/3 | 129.2 ms | 5 | 342.69 KB | 1,060 | 50.10 KB |
| z9/300/210 | 206.4 ms | 8 | 520.67 KB | 21,041 | 1.01 MB |
| z13/4809/3372 | 104.4 ms | 6 | 411.38 KB | 180 | 8.83 KB |
| z16/38475/26980 | 97.4 ms | 5 | 342.29 KB | 6 | 384 B |

## Large Dataset

| Metric | Result |
|---|---:|
| Feature count | 150,000 |
| Source GeoParquet size | 2.75 MB |
| Runtime part count | 24 |
| Runtime parts total size | 2.04 MB |
| Row-group index size | 12.14 KB |
| Source write time | 1,791.4 ms |
| Runtime build time | 2,422.6 ms |

### Large Bands

| Band | Features | Parts | Size |
|---|---:|---:|---:|
| low | 75,000 | 8 | 976.64 KB |
| mid | 37,500 | 8 | 557.55 KB |
| high | 37,500 | 8 | 551.54 KB |

### Large Tile Queries

| Tile | Time | Parts | Bytes Read | Features | MVT Size |
|---|---:|---:|---:|---:|---:|
| z3/4/3 | 219.0 ms | 8 | 976.64 KB | 2,885 | 138.38 KB |
| z9/300/210 | 516.7 ms | 16 | 1.50 MB | 63,155 | 3.10 MB |
| z13/4809/3372 | 124.0 ms | 9 | 836.96 KB | 507 | 24.90 KB |
| z16/38475/26980 | 139.0 ms | 9 | 836.96 KB | 16 | 925 B |

## Notes

- The runtime parts are smaller than the generated source GeoParquet in this synthetic road test because ZSTD compression and partition-level ordering helped the output.
- z9 is the heaviest sample because the road policy reads cumulative low + mid intro bands and the selected tile intersects a dense synthetic area.
- z13 and z16 are much lighter because bbox filtering reduces the feature count sharply.
- This test runs on local Docker storage. GCS HTTPFS latency may be higher, so production tests should include remote GCS reads, warm cache, cold cache, and concurrent tile requests.
- The benchmark script is committed at `scripts/perf/vector_tile_runtime_benchmark.py` and can be rerun with larger feature counts.
