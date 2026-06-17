"""Benchmark the exact GCS transfer path used by GriidAi.

The benchmark creates a temporary local file, uploads it through
``GCSStorageProvider.upload_file_from_path()``, optionally downloads it back,
and deletes the temporary GCS object unless ``--keep-remote`` is passed.

Run inside the backend container for the most accurate result:

    /app/.venv/bin/python scripts/perf/gcs_transfer_benchmark.py --size-mb 128 --json
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any


SCRIPT_PATH = Path(__file__).resolve()
PROJECT_ROOT = SCRIPT_PATH.parents[2] if len(SCRIPT_PATH.parents) >= 3 else Path.cwd()
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.core.config import settings
from app.services.storage import gcs
from app.services.storage.factory import get_storage_provider


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Benchmark GriidAi GCS upload/download throughput.")
    parser.add_argument("--size-mb", type=int, default=128, help="Temporary local file size in MiB.")
    parser.add_argument("--prefix", default="perf-tests/gcs-transfer", help="GCS key prefix for the temporary object.")
    parser.add_argument("--download", action="store_true", help="Also download the object after upload.")
    parser.add_argument("--keep-local", action="store_true", help="Keep the generated local temp file.")
    parser.add_argument("--keep-remote", action="store_true", help="Do not delete the temporary GCS object.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    return parser.parse_args()


def _format_bytes(value: int | float) -> str:
    size = float(value)
    units = ["B", "KB", "MB", "GB", "TB"]
    index = 0
    while size >= 1024 and index < len(units) - 1:
        size /= 1024
        index += 1
    return f"{size:.0f} {units[index]}" if index == 0 else f"{size:.2f} {units[index]}"


def _create_sparse_file(path: Path, size_bytes: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as handle:
        if size_bytes > 0:
            handle.seek(size_bytes - 1)
            handle.write(b"\0")


def _result_base(*, bucket: str, key: str, size_bytes: int, local_path: Path) -> dict[str, Any]:
    return {
        "bucket": bucket,
        "key": key,
        "gcs_uri": f"gs://{bucket}/{key}",
        "size_bytes": size_bytes,
        "size_human": _format_bytes(size_bytes),
        "local_path": str(local_path),
        "gcs_config": {
            "chunk_size_bytes": gcs.GCS_CHUNK_SIZE,
            "serial_chunk_size_bytes": gcs.GCS_SERIAL_CHUNK_SIZE,
            "parallel_threshold_bytes": gcs.GCS_PARALLEL_THRESHOLD,
            "parallel_max_bytes": gcs.GCS_PARALLEL_MAX_BYTES,
            "parallel_upload_enabled": gcs.GCS_PARALLEL_UPLOAD_ENABLED,
            "parallel_download_enabled": gcs.GCS_PARALLEL_DOWNLOAD_ENABLED,
            "upload_fallback_enabled": gcs.GCS_UPLOAD_FALLBACK_ENABLED,
            "upload_fallback_chunk_size_bytes": gcs.GCS_UPLOAD_FALLBACK_CHUNK_SIZE,
            "effective_serial_chunk_size_bytes": min(
                gcs.GCS_SERIAL_CHUNK_SIZE,
                gcs.GCS_UPLOAD_FALLBACK_CHUNK_SIZE,
            )
            if gcs.GCS_UPLOAD_FALLBACK_ENABLED and gcs.GCS_UPLOAD_FALLBACK_CHUNK_SIZE > 0
            else gcs.GCS_SERIAL_CHUNK_SIZE,
            "max_workers": gcs.GCS_MAX_WORKERS,
            "worker_type": gcs.GCS_TRANSFER_WORKER_TYPE,
            "upload_timeout_seconds": gcs.GCS_UPLOAD_TIMEOUT,
            "upload_retry_deadline_seconds": gcs.GCS_UPLOAD_RETRY_DEADLINE,
            "download_retry_deadline_seconds": gcs.GCS_DOWNLOAD_RETRY_DEADLINE,
        },
    }


async def _run(args: argparse.Namespace) -> dict[str, Any]:
    if args.size_mb <= 0:
        raise ValueError("--size-mb must be positive")

    provider = get_storage_provider()
    bucket = settings.storage.gcs_bucket
    if not bucket:
        raise RuntimeError("settings.storage.gcs_bucket is not configured")

    size_bytes = int(args.size_mb) * 1024 * 1024
    run_id = uuid.uuid4().hex
    key = f"{args.prefix.rstrip('/')}/{run_id}_{args.size_mb}MiB.bin"
    temp_dir = Path(tempfile.mkdtemp(prefix="griidai_gcs_bench_"))
    local_path = temp_dir / f"upload_{args.size_mb}MiB.bin"
    download_path = temp_dir / f"download_{args.size_mb}MiB.bin"
    result = _result_base(bucket=bucket, key=key, size_bytes=size_bytes, local_path=local_path)

    create_started = time.monotonic()
    _create_sparse_file(local_path, size_bytes)
    result["create_ms"] = round((time.monotonic() - create_started) * 1000, 2)

    upload_started = time.monotonic()
    await provider.upload_file_from_path(str(local_path), bucket, key)
    upload_elapsed = max(time.monotonic() - upload_started, 0.001)
    result["upload"] = {
        "elapsed_ms": round(upload_elapsed * 1000, 2),
        "speed_mb_s": round((size_bytes / 1024 / 1024) / upload_elapsed, 2),
    }

    exists = await provider.file_exists(bucket, key)
    result["remote_exists_after_upload"] = bool(exists)

    if args.download:
        download_started = time.monotonic()
        await provider.download_file_to_path(bucket, key, str(download_path))
        download_elapsed = max(time.monotonic() - download_started, 0.001)
        result["download"] = {
            "elapsed_ms": round(download_elapsed * 1000, 2),
            "speed_mb_s": round((size_bytes / 1024 / 1024) / download_elapsed, 2),
            "path": str(download_path),
            "size_bytes": download_path.stat().st_size if download_path.exists() else 0,
        }

    cleanup: dict[str, Any] = {"remote_deleted": False, "local_deleted": False}
    if not args.keep_remote:
        try:
            await provider.delete_file(bucket, key)
            cleanup["remote_deleted"] = True
        except Exception as exc:
            cleanup["remote_delete_error"] = str(exc)
    if not args.keep_local:
        try:
            for path in (local_path, download_path):
                if path.exists():
                    path.unlink()
            temp_dir.rmdir()
            cleanup["local_deleted"] = True
        except Exception as exc:
            cleanup["local_delete_error"] = str(exc)
    result["cleanup"] = cleanup
    return result


def _print_text(result: dict[str, Any]) -> None:
    print("GCS Transfer Benchmark")
    print(f"- Object: {result['gcs_uri']}")
    print(f"- Size: {result['size_human']}")
    print(f"- Upload: {result['upload']['elapsed_ms']} ms ({result['upload']['speed_mb_s']} MB/s)")
    if result.get("download"):
        print(f"- Download: {result['download']['elapsed_ms']} ms ({result['download']['speed_mb_s']} MB/s)")
    print(f"- Remote deleted: {result['cleanup'].get('remote_deleted')}")
    print(f"- Local deleted: {result['cleanup'].get('local_deleted')}")
    print(f"- Chunk size: {result['gcs_config']['chunk_size_bytes']} bytes")
    print(f"- Parallel max: {result['gcs_config']['parallel_max_bytes']} bytes")
    print(f"- Workers: {result['gcs_config']['max_workers']} ({result['gcs_config']['worker_type']})")


def main() -> int:
    args = _parse_args()
    result = asyncio.run(_run(args))
    if args.json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        _print_text(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
