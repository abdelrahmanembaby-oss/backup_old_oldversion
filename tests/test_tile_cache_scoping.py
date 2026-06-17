from app.services.gis.tile_runtime import build_tile_cache_key


def test_tile_cache_key_is_scoped_by_user_session_and_version():
    base = {
        "engine": "duckdb",
        "asset_id": "asset-1",
        "cache_schema_version": "v1",
        "style_hash": None,
        "z": 10,
        "x": 512,
        "y": 384,
    }

    user_a_v1 = build_tile_cache_key(
        **base,
        scope="user:user-a:session:session-a",
        tile_version=1,
    )
    user_b_v1 = build_tile_cache_key(
        **base,
        scope="user:user-b:session:session-b",
        tile_version=1,
    )
    user_a_v2 = build_tile_cache_key(
        **base,
        scope="user:user-a:session:session-a",
        tile_version=2,
    )

    assert user_a_v1 != user_b_v1
    assert user_a_v1 != user_a_v2
    assert "global" not in user_a_v1
