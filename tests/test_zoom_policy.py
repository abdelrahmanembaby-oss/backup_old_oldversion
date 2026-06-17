from app.services.gis.vector.zoom_policy import infer_zoom_policy


def test_multilingual_building_policy_from_german_name():
    policy = infer_zoom_policy(
        layer_name="Gebaeude Berlin",
        metadata={
            "geometry_types": ["Polygon"],
            "feature_count": 1_200,
            "schema": {"height": "float", "levels": "int"},
        },
    )

    assert policy["profile"] == "building"
    assert policy["tile_min_zoom"] == 13
    assert policy["tile_max_zoom"] == 22
    assert policy["render_max_zoom"] == 22
    assert policy["profile_confidence"] >= 0.6


def test_multilingual_boundary_policy_from_arabic_name_and_admin_schema():
    policy = infer_zoom_policy(
        layer_name="محافظات القاهرة",
        metadata={
            "geometry_types": ["MultiPolygon"],
            "feature_count": 120,
            "schema": {"admin_level": "int", "name_ar": "str"},
        },
    )

    assert policy["profile"] == "boundary"
    assert policy["tile_min_zoom"] == 0
    assert policy["tile_max_zoom"] == 16
    assert policy["render_max_zoom"] == 22
    assert "ar" in policy["detected_languages"]


def test_multilingual_road_policy_from_schema_and_line_geometry():
    policy = infer_zoom_policy(
        layer_name="Straßen und Wege",
        metadata={
            "geometry_types": ["LineString"],
            "feature_count": 80_000,
            "schema": {"highway": "str", "surface": "str"},
        },
    )

    assert policy["profile"] == "road"
    assert policy["tile_min_zoom"] == 3
    assert policy["tile_max_zoom"] == 20
    assert policy["render_max_zoom"] == 22


def test_generic_small_upload_allows_high_native_zoom():
    policy = infer_zoom_policy(
        layer_name="my custom polygons",
        metadata={"geometry_types": ["Polygon"], "feature_count": 10_000, "schema": {"value": "int"}},
    )

    assert policy["profile"] == "generic_vector"
    assert policy["tile_max_zoom"] == 22
    assert policy["render_max_zoom"] == 22


def test_generic_huge_upload_caps_native_zoom():
    policy = infer_zoom_policy(
        layer_name="unclassified polygons",
        metadata={"geometry_types": ["Polygon"], "feature_count": 3_000_000, "schema": {"value": "int"}},
    )

    assert policy["profile"] == "generic_vector"
    assert policy["tile_max_zoom"] == 16
    assert policy["render_max_zoom"] == 22
