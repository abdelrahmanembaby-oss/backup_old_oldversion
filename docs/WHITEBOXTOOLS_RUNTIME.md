# WhiteboxTools Runtime

GriidAI uses the `whitebox` Python package plus the native WhiteboxTools binary for hydrology, terrain, stream-network, raster GIS, image-analysis, and LiDAR workflows.

The Python package alone is not enough. The Docker images pre-bake and smoke-test the native binary so agent-generated tools can use WhiteboxTools without runtime downloads.

## Where It Is Installed

- Python dependency: `whitebox==2.3.6`
- FastAPI image: `Dockerfile`
- Celery worker image: `Dockerfile.celery`
- Cloud Run image: `Dockerfile.cloudrun`
- Build-time binary verification: `scripts/bootstrap/whitebox_smoke.py`
- Build-time hydrology verification: `scripts/bootstrap/whitebox_hydrology_smoke.py`

## Rebuild Local Docker Images

From `GriidAi-Backend`:

```powershell
docker compose -f docker-compose.dev.yml build app --progress=plain
docker compose -f docker-compose.dev.yml build celery-worker --progress=plain
docker compose -f docker-compose.dev.yml up -d app celery-worker
```

## Verify Running Containers

```powershell
docker exec griidai_fastapi_dev /app/.venv/bin/python /app/scripts/bootstrap/whitebox_smoke.py
docker exec griidai_fastapi_dev /app/.venv/bin/python /app/scripts/bootstrap/whitebox_hydrology_smoke.py
docker exec griidai_celery_dev /app/.venv/bin/python /app/scripts/bootstrap/whitebox_smoke.py
docker exec griidai_celery_dev /app/.venv/bin/python /app/scripts/bootstrap/whitebox_hydrology_smoke.py
```

Expected output includes:

```text
WhiteboxTools tools available: 456
WhiteboxTools hydrology smoke passed
```

## Hydrology Tools To Expect

Common hydrology and terrain tools are exposed by the Python wrapper with snake_case names, for example:

- `breach_depressions`
- `fill_depressions`
- `d8_flow_accumulation`
- `d_inf_flow_accumulation`
- `extract_streams`
- `raster_streams_to_vector`
- `watershed`

Quick check:

```powershell
docker exec griidai_celery_dev /app/.venv/bin/python -c "import whitebox; wbt=whitebox.WhiteboxTools(); tools=wbt.list_tools(); print(len(tools)); print([k for k in sorted(tools) if 'flow_accum' in k.lower() or 'stream' in k.lower() or 'watershed' in k.lower()][:40])"
```

## Agent Usage Rules

Agent-generated tools may import `whitebox` and instantiate `whitebox.WhiteboxTools()`.

Generated tools should:

- Resolve uploaded/session files with `storage.get_path()`.
- Keep the WhiteboxTools working directory inside the session workspace.
- Set `wbt.verbose = False`.
- Return generated outputs through `ToolResult.artifacts`.
- Use GDAL/rasterio around WhiteboxTools for CRS alignment, clipping, reprojection, and COG-safe output preparation.

## Troubleshooting

If Docker build fails while downloading WhiteboxTools:

1. Re-run the build. The smoke script retries multiple URLs.
2. If the official WhiteboxGeo download is unstable, set `WHITEBOXTOOLS_DOWNLOAD_URL` to a reliable internal mirror of the expected WhiteboxTools zip.
3. Rebuild the affected image after setting the environment variable.

If a running container cannot import `whitebox`, it was not recreated from the latest image. Rebuild and recreate:

```powershell
docker compose -f docker-compose.dev.yml build app celery-worker
docker compose -f docker-compose.dev.yml up -d app celery-worker
```

If `whitebox` imports but hydrology tools fail, run:

```powershell
docker exec griidai_celery_dev /app/.venv/bin/python /app/scripts/bootstrap/whitebox_hydrology_smoke.py
```

This isolates whether the issue is the WhiteboxTools runtime or the agent-generated workflow code.
