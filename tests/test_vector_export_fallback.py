import pytest

from app.constants.formats import FORMAT_REGISTRY


def test_vector_export_uses_geopandas_fallback_when_gdal_cannot_open_geoparquet(monkeypatch, tmp_path):
    pytest.importorskip("osgeo", reason="Vector export module requires GDAL/osgeo")
    from app.services.gis.vector import export as export_module

    source = tmp_path / "roads.parquet"
    source.write_bytes(b"placeholder")
    fallback_output = tmp_path / "roads.geojson"
    fallback_output.write_text("{}", encoding="utf-8")
    called = {}

    monkeypatch.setattr(export_module.gdal, "OpenEx", lambda *args, **kwargs: None)

    def fake_fallback(**kwargs):
        called.update(kwargs)
        return [fallback_output]

    monkeypatch.setattr(export_module, "_export_vector_with_geopandas_fallback", fake_fallback)

    result = export_module.export_vector_to_format(
        source_path=source,
        output_dir=tmp_path,
        asset_name="roads",
        format_config=FORMAT_REGISTRY["geojson"],
    )

    assert result == [fallback_output]
    assert called["source_path"] == source
    assert called["asset_name"] == "roads"
    assert called["format_config"].format_id == "geojson"
