import importlib


def _reload_gcs(monkeypatch, *, enabled: str = "true", max_bytes: str = "33554432"):
    monkeypatch.setenv("GCS_PARALLEL_UPLOAD_ENABLED", enabled)
    monkeypatch.setenv("GCS_PARALLEL_THRESHOLD_BYTES", str(16 * 1024 * 1024))
    monkeypatch.setenv("GCS_PARALLEL_MAX_BYTES", max_bytes)
    monkeypatch.setenv("GCS_CHUNK_SIZE_BYTES", str(8 * 1024 * 1024))
    monkeypatch.setenv("GCS_SERIAL_CHUNK_SIZE_BYTES", str(8 * 1024 * 1024))

    import app.services.storage.gcs as gcs

    return importlib.reload(gcs)


def test_parallel_upload_is_capped_for_local_stability(monkeypatch):
    gcs = _reload_gcs(monkeypatch)
    provider = gcs.GCSStorageProvider.__new__(gcs.GCSStorageProvider)

    assert provider._should_use_parallel_upload(8 * 1024 * 1024) is False
    assert provider._should_use_parallel_upload(16 * 1024 * 1024) is True
    assert provider._should_use_parallel_upload(32 * 1024 * 1024) is True
    assert provider._should_use_parallel_upload(64 * 1024 * 1024) is False
    assert provider._should_use_parallel_upload(700 * 1024 * 1024) is False


def test_parallel_upload_can_be_disabled(monkeypatch):
    gcs = _reload_gcs(monkeypatch, enabled="false")
    provider = gcs.GCSStorageProvider.__new__(gcs.GCSStorageProvider)

    assert provider._should_use_parallel_upload(16 * 1024 * 1024) is False


def test_parallel_upload_max_zero_means_unlimited(monkeypatch):
    gcs = _reload_gcs(monkeypatch, max_bytes="0")
    provider = gcs.GCSStorageProvider.__new__(gcs.GCSStorageProvider)

    assert provider._should_use_parallel_upload(700 * 1024 * 1024) is True
