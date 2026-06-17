"""Summarize large-vector preprocessing and publish timings from backend logs.

Typical usage from the backend repo root:

    docker logs --tail 5000 griidai_celery_dev |
        python scripts/perf/vector_preprocess_log_report.py --asset-id <asset-id>

The script accepts either console logs or JSON logs and extracts the timing
events added around vector preprocessing, DuckDB runtime build, artifact publish,
and GCS transfer.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any


KNOWN_EVENTS = (
    "preprocess_asset_phase_timing",
    "vector_preprocess_phase_timing",
    "vector_preprocess_completed_timing",
    "preprocess_asset_completed_timing",
    "artifact_publish_phase_started",
    "artifact_publish_phase_finished",
    "artifact_publish_phase_failed",
    "gcs_artifact_upload_batch_started",
    "gcs_artifact_upload_batch_finished",
    "gcs_artifact_upload_started",
    "gcs_artifact_upload_finished",
    "gcs_artifact_parallel_upload_failed",
    "gcs_upload_finished",
    "gcs_upload_failed",
    "duckdb_tile_runtime_built",
    "duckdb_tile_prewarm_finished",
    "duckdb_tile_prewarm_failed",
)

ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
KEY_VALUE_RE = re.compile(r"(?P<key>[A-Za-z_][A-Za-z0-9_]*)=(?P<value>(?:'[^']*')|(?:\"[^\"]*\")|[^\s]+)")


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Summarize GriidAi vector preprocessing timings from logs.")
    parser.add_argument("--log-file", type=Path, help="Read logs from this file instead of stdin.")
    parser.add_argument("--asset-id", help="Only include records for this asset id.")
    parser.add_argument("--session-id", help="Only include records for this session id.")
    parser.add_argument("--json", action="store_true", help="Print machine-readable JSON.")
    parser.add_argument("--show-events", action="store_true", help="Include raw extracted events in Markdown output.")
    return parser.parse_args()


def _read_lines(path: Path | None) -> list[str]:
    if path:
        return path.read_text(encoding="utf-8", errors="replace").splitlines()
    return sys.stdin.read().splitlines()


def _clean_line(line: str) -> str:
    return ANSI_RE.sub("", line).strip()


def _find_event(line: str, data: dict[str, Any] | None = None) -> str | None:
    if data:
        event = data.get("event") or data.get("message") or data.get("msg")
        if isinstance(event, str) and event in KNOWN_EVENTS:
            return event
    for event in KNOWN_EVENTS:
        if event in line:
            return event
    return None


def _parse_scalar(value: Any) -> Any:
    if not isinstance(value, str):
        return value
    cleaned = value.strip().strip("'\"")
    lowered = cleaned.lower()
    if lowered in {"true", "false"}:
        return lowered == "true"
    if lowered in {"none", "null"}:
        return None
    try:
        if "." in cleaned:
            return float(cleaned)
        return int(cleaned)
    except ValueError:
        return cleaned


def _parse_record(line: str) -> dict[str, Any] | None:
    clean = _clean_line(line)
    if not clean:
        return None

    json_data: dict[str, Any] | None = None
    if clean.startswith("{") and clean.endswith("}"):
        try:
            loaded = json.loads(clean)
            if isinstance(loaded, dict):
                json_data = loaded
        except json.JSONDecodeError:
            json_data = None

    event = _find_event(clean, json_data)
    if event is None:
        return None

    record: dict[str, Any] = {"event": event}
    if json_data:
        for key, value in json_data.items():
            if key not in {"event", "message", "msg"}:
                record[key] = _parse_scalar(value)

    for match in KEY_VALUE_RE.finditer(clean):
        key = match.group("key")
        value = match.group("value")
        if key not in record:
            record[key] = _parse_scalar(value)

    return record


def _matches(record: dict[str, Any], *, asset_id: str | None, session_id: str | None) -> bool:
    if asset_id:
        direct_asset_id = str(record.get("asset_id") or "")
        asset_ids_value = record.get("asset_ids")
        if isinstance(asset_ids_value, list):
            asset_ids_text = ",".join(str(item) for item in asset_ids_value)
        else:
            asset_ids_text = str(asset_ids_value or "")
        storage_path_text = str(record.get("storage_path") or "")
        if (
            direct_asset_id != str(asset_id)
            and str(asset_id) not in asset_ids_text
            and str(asset_id) not in storage_path_text
        ):
            return False
    if session_id and str(record.get("session_id") or "") != str(session_id):
        return False
    return True


def _format_ms(value: Any) -> str:
    try:
        ms = float(value)
    except (TypeError, ValueError):
        return "-"
    if ms >= 60_000:
        return f"{ms / 60_000:.2f} min"
    if ms >= 1000:
        return f"{ms / 1000:.2f} s"
    return f"{ms:.0f} ms"


def _format_bytes(value: Any) -> str:
    try:
        size = float(value)
    except (TypeError, ValueError):
        return "-"
    units = ["B", "KB", "MB", "GB", "TB"]
    index = 0
    while size >= 1024 and index < len(units) - 1:
        size /= 1024
        index += 1
    if index == 0:
        return f"{size:.0f} {units[index]}"
    return f"{size:.2f} {units[index]}"


def _summarize(records: list[dict[str, Any]]) -> dict[str, Any]:
    by_event: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        by_event[str(record["event"])].append(record)

    vector_phases = [
        r for r in by_event["vector_preprocess_phase_timing"]
        if isinstance(r.get("phase"), str)
    ]
    task_phases = [
        r for r in by_event["preprocess_asset_phase_timing"]
        if isinstance(r.get("phase"), str)
    ]
    uploads = by_event["gcs_upload_finished"]
    upload_failures = by_event["gcs_upload_failed"]
    artifact_uploads = by_event["gcs_artifact_upload_finished"]

    return {
        "event_count": len(records),
        "events_by_name": {name: len(items) for name, items in sorted(by_event.items())},
        "task_phases": task_phases,
        "vector_phases": vector_phases,
        "vector_total": by_event["vector_preprocess_completed_timing"][-1:] or [],
        "task_total": by_event["preprocess_asset_completed_timing"][-1:] or [],
        "artifact_publish": (
            by_event["artifact_publish_phase_finished"][-1:]
            or by_event["artifact_publish_phase_failed"][-1:]
            or []
        ),
        "gcs_upload_batch": by_event["gcs_artifact_upload_batch_finished"][-1:] or [],
        "gcs_uploads": uploads,
        "gcs_upload_failures": upload_failures,
        "artifact_uploads": artifact_uploads,
        "duckdb_runtime": by_event["duckdb_tile_runtime_built"][-1:] or [],
        "prewarm": (
            by_event["duckdb_tile_prewarm_finished"][-1:]
            or by_event["duckdb_tile_prewarm_failed"][-1:]
            or []
        ),
    }


def _print_markdown(summary: dict[str, Any], records: list[dict[str, Any]], *, show_events: bool) -> None:
    print("# Vector Preprocessing Timing Report")
    print()
    print(f"- Extracted events: `{summary['event_count']}`")

    task_total = (summary["task_total"] or [{}])[-1]
    vector_total = (summary["vector_total"] or [{}])[-1]
    publish = (summary["artifact_publish"] or [{}])[-1]
    batch = (summary["gcs_upload_batch"] or [{}])[-1]

    if task_total:
        print(f"- Task total: `{_format_ms(task_total.get('elapsed_ms'))}`")
    if vector_total:
        print(f"- Vector preprocessing total: `{_format_ms(vector_total.get('elapsed_ms'))}`")
    if publish:
        print(
            "- Artifact publish: "
            f"`{_format_ms(publish.get('elapsed_ms'))}` "
            f"mode=`{publish.get('mode', '-')}` status=`{publish.get('status', '-')}`"
        )
    if batch:
        print(
            "- GCS artifact batch: "
            f"`{_format_ms(batch.get('elapsed_ms'))}` "
            f"size=`{_format_bytes(batch.get('total_size_bytes'))}` "
            f"speed=`{batch.get('upload_speed_mb_s', '-')}` MB/s"
        )

    print()
    print("## Task Phases")
    print()
    print("| Phase | Time | Size | Notes |")
    print("|---|---:|---:|---|")
    for record in summary["task_phases"]:
        notes = []
        if record.get("artifact_count") is not None:
            notes.append(f"artifacts={record.get('artifact_count')}")
        print(
            f"| `{record.get('phase')}` | `{_format_ms(record.get('elapsed_ms'))}` | "
            f"`{_format_bytes(record.get('file_size_bytes'))}` | {'; '.join(notes) or '-'} |"
        )

    print()
    print("## Vector Phases")
    print()
    print("| Phase | Time | Output/Runtime Size | Notes |")
    print("|---|---:|---:|---|")
    for record in summary["vector_phases"]:
        size = (
            record.get("runtime_artifact_size_bytes")
            or record.get("output_file_size_bytes")
            or record.get("hints_size_bytes")
        )
        notes = []
        for key in ("feature_count", "layout", "partition_strategy", "runtime_artifact_count", "explicit_path_count"):
            if record.get(key) is not None:
                notes.append(f"{key}={record.get(key)}")
        print(
            f"| `{record.get('phase')}` | `{_format_ms(record.get('elapsed_ms'))}` | "
            f"`{_format_bytes(size)}` | {'; '.join(notes) or '-'} |"
        )

    if summary["gcs_uploads"] or summary["gcs_upload_failures"]:
        print()
        print("## GCS Uploads")
        print()
        print("| Event | Mode | Size | Time | Speed | Path |")
        print("|---|---|---:|---:|---:|---|")
        for record in summary["gcs_uploads"] + summary["gcs_upload_failures"]:
            print(
                f"| `{record.get('event')}` | `{record.get('mode', '-')}` | "
                f"`{_format_bytes(record.get('size_bytes'))}` | `{_format_ms(record.get('elapsed_ms'))}` | "
                f"`{record.get('upload_speed_mb_s', '-')}` | `{record.get('storage_path', '-')}` |"
            )

    if show_events:
        print()
        print("## Extracted Events")
        print()
        print("```json")
        print(json.dumps(records, indent=2, ensure_ascii=False))
        print("```")


def main() -> int:
    args = _parse_args()
    records: list[dict[str, Any]] = []
    for line in _read_lines(args.log_file):
        record = _parse_record(line)
        if record and _matches(record, asset_id=args.asset_id, session_id=args.session_id):
            records.append(record)

    summary = _summarize(records)
    if args.json:
        print(json.dumps({"summary": summary, "events": records}, indent=2, ensure_ascii=False))
    else:
        _print_markdown(summary, records, show_events=args.show_events)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
