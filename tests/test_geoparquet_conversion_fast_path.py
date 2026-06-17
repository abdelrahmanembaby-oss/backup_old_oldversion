import pyarrow as pa
import pyarrow.parquet as pq

from app.services.gis.vector.conversion import _geoparquet_has_valid_fid


def _write_fid_table(path, values):
    table = pa.table({"griidai_fid": pa.array(values, type=pa.int64()), "value": pa.array(values, type=pa.int64())})
    pq.write_table(table, path)


def test_geoparquet_valid_fid_fast_path_accepts_unique_non_null_ids(tmp_path):
    path = tmp_path / "valid.parquet"
    _write_fid_table(path, [0, 1, 2])

    assert _geoparquet_has_valid_fid(path) is True


def test_geoparquet_valid_fid_fast_path_rejects_duplicate_ids(tmp_path):
    path = tmp_path / "duplicate.parquet"
    _write_fid_table(path, [0, 0, 1])

    assert _geoparquet_has_valid_fid(path) is False


def test_geoparquet_valid_fid_fast_path_rejects_null_ids(tmp_path):
    path = tmp_path / "null.parquet"
    table = pa.table({"griidai_fid": pa.array([0, None, 2], type=pa.int64())})
    pq.write_table(table, path)

    assert _geoparquet_has_valid_fid(path) is False
