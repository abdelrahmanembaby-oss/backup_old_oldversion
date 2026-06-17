from pathlib import Path

from app.core.execution.utils import (
    _filter_missing_optional_publish_artifacts,
    _parallel_publish_prepared_artifacts_decision,
)


class _StorageStub:
    @staticmethod
    def _is_system_vector_runtime_data_part(file_metadata):
        metadata = file_metadata or {}
        return (
            metadata.get("engine") == "duckdb"
            and metadata.get("tile_storage_layout") == "canonical_partitioned_geoparquet"
            and metadata.get("partition_role") == "canonical_data_part"
        )

    @staticmethod
    def _resolve_path(path):
        return Path(path)


def _runtime_data_part(path: str = "part.parquet") -> dict:
    return {
        "path": path,
        "asset_id": "asset-1",
        "purpose": "data",
        "file_format": "geoparquet",
        "file_metadata": {
            "engine": "duckdb",
            "tile_storage_layout": "canonical_partitioned_geoparquet",
            "partition_role": "canonical_data_part",
            "runtime_path_id": "low_intro:0",
            "tile_version": 1,
        },
    }


def test_parallel_publish_accepts_system_duckdb_runtime_artifacts(monkeypatch):
    monkeypatch.setenv("GCS_ARTIFACT_PARALLEL_UPLOAD_ENABLED", "true")

    ok, reason, details = _parallel_publish_prepared_artifacts_decision(
        _StorageStub(),
        [
            _runtime_data_part("part_0000.parquet"),
            {
                "path": "hints.json",
                "asset_id": "asset-1",
                "purpose": "tile_runtime_hints",
                "file_format": "json",
                "file_metadata": {"engine": "duckdb", "tile_version": 1},
            },
            {
                "path": "row_group_index.parquet",
                "asset_id": "asset-1",
                "purpose": "tile_runtime_index",
                "file_format": "parquet",
                "file_metadata": {"engine": "duckdb", "tile_version": 1},
            },
        ],
    )

    assert ok is True
    assert reason is None
    assert details == {}


def test_parallel_publish_rejects_user_data_artifact_with_reason(monkeypatch):
    monkeypatch.setenv("GCS_ARTIFACT_PARALLEL_UPLOAD_ENABLED", "true")

    ok, reason, details = _parallel_publish_prepared_artifacts_decision(
        _StorageStub(),
        [
            _runtime_data_part("part_0000.parquet"),
            {
                "path": "derived.parquet",
                "asset_id": "asset-1",
                "purpose": "data",
                "file_format": "geoparquet",
                "file_metadata": {"engine": "duckdb"},
            },
        ],
    )

    assert ok is False
    assert reason == "artifact_not_parallel_prepared"
    assert details["rejection_count"] == 1
    assert details["rejections"][0]["reason"] == "data_not_system_vector_runtime_or_container_prepared_part"


def test_parallel_publish_accepts_container_preprocess_children(monkeypatch):
    monkeypatch.setenv("GCS_ARTIFACT_PARALLEL_UPLOAD_ENABLED", "true")

    ok, reason, details = _parallel_publish_prepared_artifacts_decision(
        _StorageStub(),
        [
            {
                "path": "child.parquet",
                "asset_id": "child-1",
                "purpose": "data",
                "file_format": "geoparquet",
                "asset_role": "container_child",
                "file_metadata": {"system_prepared_artifact": "container_preprocess_child"},
            },
            {
                "path": "child.csv",
                "asset_id": "child-2",
                "purpose": "data",
                "file_format": "csv",
                "asset_role": "container_child",
                "file_metadata": {"system_prepared_artifact": "container_preprocess_child"},
            },
        ],
    )

    assert ok is True
    assert reason is None
    assert details == {}


def test_parallel_publish_can_be_disabled(monkeypatch):
    monkeypatch.setenv("GCS_ARTIFACT_PARALLEL_UPLOAD_ENABLED", "false")

    ok, reason, details = _parallel_publish_prepared_artifacts_decision(
        _StorageStub(),
        [_runtime_data_part("part_0000.parquet"), _runtime_data_part("part_0001.parquet")],
    )

    assert ok is False
    assert reason == "disabled_by_env"
    assert details == {}


def test_missing_runtime_hints_are_skipped_before_publish(tmp_path):
    data_path = tmp_path / "child.parquet"
    data_path.write_bytes(b"PAR1")

    artifacts = [
        _runtime_data_part(str(data_path)),
        {
            "path": str(tmp_path / "missing.yosegi_hints.json"),
            "asset_id": "asset-1",
            "purpose": "tile_runtime_hints",
            "file_format": "json",
            "file_metadata": {"engine": "duckdb", "tile_version": 1},
        },
    ]

    filtered, skipped = _filter_missing_optional_publish_artifacts(_StorageStub(), artifacts)

    assert skipped == 1
    assert filtered == [artifacts[0]]
