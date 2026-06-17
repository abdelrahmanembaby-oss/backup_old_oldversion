"""Tabular export helpers."""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Callable

import duckdb

from app.constants.formats import FormatConfig
from app.core.execution.base import DataValidationError


def _sql_literal(value: str) -> str:
    return value.replace("'", "''")


def _read_relation_sql(source_path: Path) -> str:
    suffix = source_path.suffix.lower()
    source = _sql_literal(str(source_path))
    if suffix == ".parquet":
        return f"read_parquet('{source}')"
    if suffix in {".csv", ".tsv"}:
        return f"read_csv_auto('{source}', HEADER=TRUE)"
    raise DataValidationError(f"Tabular export does not support source format '{suffix}'.")


def export_tabular_to_format(
    *,
    source_path: Path,
    output_path: Path,
    format_config: FormatConfig,
    report_progress: Callable[[str, float | None], None] | None = None,
    progress_start: float = 0.0,
    progress_end: float = 100.0,
) -> list[Path]:
    """Export a table asset to CSV or Parquet."""
    fmt = format_config.format_id
    if fmt not in {"csv", "parquet"}:
        raise DataValidationError(f"Unsupported tabular export format: {fmt}")

    source_path = Path(source_path)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    progress = report_progress or (lambda _message, _percent=None: None)

    progress("Preparing table export...", progress_start)

    source_suffix = source_path.suffix.lower()
    target_suffix = output_path.suffix.lower()
    if fmt == "parquet" and source_suffix == ".parquet":
        shutil.copyfile(source_path, output_path)
        progress("Table export ready.", progress_end)
        return [output_path]
    if fmt == "csv" and source_suffix == ".csv":
        shutil.copyfile(source_path, output_path)
        progress("Table export ready.", progress_end)
        return [output_path]

    relation = _read_relation_sql(source_path)
    target = _sql_literal(str(output_path))
    try:
        con = duckdb.connect(database=":memory:")
        try:
            progress("Writing table export...", (progress_start + progress_end) / 2)
            if fmt == "csv":
                if target_suffix != ".csv":
                    output_path = output_path.with_suffix(".csv")
                    target = _sql_literal(str(output_path))
                con.execute(f"COPY (SELECT * FROM {relation}) TO '{target}' (HEADER, DELIMITER ',')")
            else:
                if target_suffix != ".parquet":
                    output_path = output_path.with_suffix(".parquet")
                    target = _sql_literal(str(output_path))
                con.execute(f"COPY (SELECT * FROM {relation}) TO '{target}' (FORMAT PARQUET)")
        finally:
            con.close()
    except Exception as exc:
        raise DataValidationError(f"Failed to export tabular data: {exc}") from exc

    progress("Table export ready.", progress_end)
    return [output_path]
