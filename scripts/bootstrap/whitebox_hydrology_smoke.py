"""Run a tiny WhiteboxTools hydrology workflow for image-build verification."""

from __future__ import annotations

import tempfile
from pathlib import Path

import numpy as np
import rasterio
import whitebox
from rasterio.transform import from_origin


def _write_test_dem(path: Path) -> None:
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
        path,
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


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="whitebox-hydrology-") as temp_dir:
        work_dir = Path(temp_dir)
        dem_path = work_dir / "dem.tif"
        breached_path = work_dir / "breached.tif"
        flow_path = work_dir / "flow_accum.tif"
        _write_test_dem(dem_path)

        wbt = whitebox.WhiteboxTools()
        wbt.verbose = False
        wbt.set_working_dir(str(work_dir))

        breach_status = wbt.breach_depressions(dem_path.name, breached_path.name)
        if breach_status != 0 or not breached_path.exists() or breached_path.stat().st_size <= 0:
            raise RuntimeError(f"WhiteboxTools breach_depressions smoke failed: status={breach_status}")

        flow_status = wbt.d_inf_flow_accumulation(breached_path.name, flow_path.name)
        if flow_status != 0 or not flow_path.exists() or flow_path.stat().st_size <= 0:
            raise RuntimeError(f"WhiteboxTools d_inf_flow_accumulation smoke failed: status={flow_status}")

        print("WhiteboxTools hydrology smoke passed")


if __name__ == "__main__":
    main()
