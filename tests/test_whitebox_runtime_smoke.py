import os

import pytest


pytestmark = pytest.mark.slow


@pytest.mark.skipif(
    os.getenv("RUN_WHITEBOX_RUNTIME_SMOKE") != "1",
    reason="Set RUN_WHITEBOX_RUNTIME_SMOKE=1 to run the WhiteboxTools binary smoke test.",
)
def test_whitebox_hydrology_runtime_smoke(tmp_path) -> None:
    import numpy as np
    import rasterio
    import whitebox
    from rasterio.transform import from_origin

    dem_path = tmp_path / "DEM.tif"
    dem = np.array(
        [
            [10, 10, 10, 10, 10],
            [10, 8, 8, 8, 10],
            [10, 8, 5, 8, 10],
            [10, 8, 8, 8, 10],
            [10, 10, 10, 10, 10],
        ],
        dtype="float32",
    )
    with rasterio.open(
        dem_path,
        "w",
        driver="GTiff",
        height=dem.shape[0],
        width=dem.shape[1],
        count=1,
        dtype=dem.dtype,
        crs="EPSG:3857",
        transform=from_origin(0, 5, 1, 1),
        nodata=-9999,
    ) as dataset:
        dataset.write(dem, 1)

    wbt = whitebox.WhiteboxTools()
    wbt.verbose = False
    wbt.set_working_dir(str(tmp_path))

    breached = tmp_path / "breached.tif"
    flow_accum = tmp_path / "flow_accum.tif"

    assert wbt.breach_depressions(dem_path.name, breached.name) == 0
    assert breached.exists() and breached.stat().st_size > 0

    assert wbt.d_inf_flow_accumulation(breached.name, flow_accum.name) == 0
    assert flow_accum.exists() and flow_accum.stat().st_size > 0
