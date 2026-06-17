from types import SimpleNamespace

from app.models.files import AssetFileStatus
from app.services.assets.service import AssetService


def _file(name: str, *, purpose: str = "sidecar", status=AssetFileStatus.ACTIVE):
    return SimpleNamespace(
        filename=name,
        file_format=name.rsplit(".", 1)[-1],
        purpose=purpose,
        status=status,
        deleted_at=None,
        storage_path=f"sessions/test/assets/{name}",
    )


def test_shapefile_component_map_uses_same_logical_stem():
    primary = _file("Roads.shp", purpose="original")
    asset = SimpleNamespace(
        files=[
            primary,
            _file("Roads.shx"),
            _file("Roads.dbf"),
            _file("Roads.prj"),
            _file("Roads.shp.xml"),
            _file("OtherRoads.shx"),
            _file("Roads.sbx", status=AssetFileStatus.PURGED),
        ]
    )

    components = AssetService._build_shapefile_component_map(asset, primary)

    assert components[".shp"] is primary
    assert components[".shx"].filename == "Roads.shx"
    assert components[".dbf"].filename == "Roads.dbf"
    assert components[".prj"].filename == "Roads.prj"
    assert components[".shp.xml"].filename == "Roads.shp.xml"
    assert components[".shx"].filename != "OtherRoads.shx"
    assert ".sbx" not in components


def test_shapefile_primary_detection_and_vsi_path():
    assert AssetService._is_shapefile_primary(_file("Metro.shp", purpose="original"))
    assert AssetService._to_vsi_path("bucket", "/sessions/a/assets/file.shp") == (
        "/vsigs/bucket/sessions/a/assets/file.shp"
    )
