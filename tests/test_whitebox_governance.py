import pytest

from app.core.execution.utils import validate_dynamic_tool_code


def test_dynamic_tool_validator_allows_whitebox_tools() -> None:
    code = """
from app.sdk import ToolResult
import whitebox


def main():
    wbt = whitebox.WhiteboxTools()
    wbt.verbose = False
    return ToolResult(
        message="WhiteboxTools is available.",
        payload={"version": wbt.version()},
        artifacts=[],
    )
"""

    validate_dynamic_tool_code(code, "whitebox_smoke")


def test_dynamic_tool_validator_still_rejects_print_calls() -> None:
    code = """
from app.sdk import ToolResult
import whitebox


def main():
    wbt = whitebox.WhiteboxTools()
    print(wbt.version())
    return ToolResult(message="done", payload={}, artifacts=[])
"""

    with pytest.raises(ValueError, match="contains print\\(\\) calls"):
        validate_dynamic_tool_code(code, "whitebox_print_guard")


def test_dynamic_tool_validator_rejects_whitebox_cli_style_input_keyword() -> None:
    code = """
from app.sdk import ToolResult
import whitebox


def main():
    wbt = whitebox.WhiteboxTools()
    wbt.verbose = False
    status = wbt.fill_depressions(i="dem.tif", output="filled.tif", fix_flats=True)
    return ToolResult(message="done", payload={"status": status}, artifacts=[])
"""

    with pytest.raises(ValueError, match="invalid WhiteboxTools wrapper calls"):
        validate_dynamic_tool_code(code, "whitebox_bad_i_keyword")


def test_dynamic_tool_validator_rejects_wrong_whitebox_wang_liu_method_name() -> None:
    code = """
from app.sdk import ToolResult
import whitebox


def main():
    wbt = whitebox.WhiteboxTools()
    wbt.verbose = False
    status = wbt.fill_depressions_wang_liu("dem.tif", "filled.tif", fix_flats=True)
    return ToolResult(message="done", payload={"status": status}, artifacts=[])
"""

    with pytest.raises(ValueError, match="fill_depressions_wang_and_liu"):
        validate_dynamic_tool_code(code, "whitebox_bad_wang_liu_name")


def test_dynamic_tool_validator_rejects_wrong_whitebox_stream_order_method_name() -> None:
    code = """
from app.sdk import ToolResult
import whitebox


def main():
    wbt = whitebox.WhiteboxTools()
    wbt.verbose = False
    status = wbt.stream_order("d8_fdir.tif", "streams.tif", "order.tif")
    return ToolResult(message="done", payload={"status": status}, artifacts=[])
"""

    with pytest.raises(ValueError, match="strahler_stream_order"):
        validate_dynamic_tool_code(code, "whitebox_bad_stream_order_name")


def test_dynamic_tool_validator_rejects_str_path_after_whitebox_working_dir() -> None:
    code = """
from pathlib import Path
from app.sdk import ToolResult
import whitebox


def main():
    work_dir = Path("work")
    dem = work_dir / "dem.tif"
    output = work_dir / "d8_fdir.tif"
    wbt = whitebox.WhiteboxTools()
    wbt.set_working_dir(str(work_dir))
    status = wbt.d8_pointer(str(dem), str(output))
    return ToolResult(message="done", payload={"status": status}, artifacts=[])
"""

    with pytest.raises(ValueError, match="filenames after set_working_dir"):
        validate_dynamic_tool_code(code, "whitebox_bad_workdir_paths")


def test_dynamic_tool_validator_allows_filenames_after_whitebox_working_dir() -> None:
    code = """
from pathlib import Path
from app.sdk import ToolResult
import whitebox


def main():
    work_dir = Path("work")
    wbt = whitebox.WhiteboxTools()
    wbt.set_working_dir(str(work_dir))
    status = wbt.d8_pointer("dem.tif", "d8_fdir.tif")
    return ToolResult(message="done", payload={"status": status}, artifacts=[])
"""

    validate_dynamic_tool_code(code, "whitebox_good_workdir_filenames")


def test_dynamic_tool_validator_allows_gdal_str_paths_after_whitebox_working_dir() -> None:
    code = """
from pathlib import Path
from app.sdk import ToolResult
from osgeo import gdal
import whitebox


def main():
    work_dir = Path("work")
    wbt = whitebox.WhiteboxTools()
    wbt.set_working_dir(str(work_dir))
    src = gdal.Open(str(work_dir / "flow_direction_d8.tif"))
    gdal.Translate(str(work_dir / "final.tif"), src)
    status = wbt.d8_pointer("dem.tif", "d8_fdir.tif")
    return ToolResult(message="done", payload={"status": status}, artifacts=[])
"""

    validate_dynamic_tool_code(code, "whitebox_allows_gdal_paths")


def test_dynamic_tool_validator_rejects_zstd_rasterio_outputs_in_whitebox_pipeline() -> None:
    code = """
from pathlib import Path
from app.sdk import ToolResult
import rasterio
import whitebox


def main():
    work_dir = Path("work").resolve()
    wbt = whitebox.WhiteboxTools()
    wbt.set_working_dir(str(work_dir))
    profile = {"driver": "GTiff", "compress": "zstd", "zstd_level": 3}
    with rasterio.open(work_dir / "streams_mask.tif", "w", **profile):
        pass
    status = wbt.raster_streams_to_vector("streams_mask.tif", "d8_fdir.tif", "streams.shp")
    return ToolResult(message="done", payload={"status": status}, artifacts=[])
"""

    with pytest.raises(ValueError, match="ZSTD-compressed rasters"):
        validate_dynamic_tool_code(code, "whitebox_bad_zstd_rasterio")


def test_dynamic_tool_validator_rejects_zstd_gdal_options_in_whitebox_pipeline() -> None:
    code = """
from pathlib import Path
from app.sdk import ToolResult
from osgeo import gdal
import whitebox


def main():
    work_dir = Path("work").resolve()
    wbt = whitebox.WhiteboxTools()
    wbt.set_working_dir(str(work_dir))
    gdal.Translate(str(work_dir / "flowacc.tif"), str(work_dir / "src.tif"), creationOptions=["COMPRESS=ZSTD"])
    status = wbt.extract_streams("flowacc.tif", "streams.tif", threshold=100)
    return ToolResult(message="done", payload={"status": status}, artifacts=[])
"""

    with pytest.raises(ValueError, match="ZSTD-compressed rasters"):
        validate_dynamic_tool_code(code, "whitebox_bad_zstd_gdal")


def test_dynamic_tool_validator_rejects_shutil_copyfile_in_whitebox_pipeline() -> None:
    code = """
from pathlib import Path
from app.sdk import storage, ToolResult
import shutil
import whitebox


def main():
    work_dir = Path("work").resolve()
    src = storage.get_path("A4CZ5TJ")
    shutil.copyfile(src, work_dir / "flowdir_d8.tif")
    wbt = whitebox.WhiteboxTools()
    wbt.set_working_dir(str(work_dir))
    status = wbt.raster_streams_to_vector("streams.tif", "flowdir_d8.tif", "streams.shp")
    return ToolResult(message="done", payload={"status": status}, artifacts=[])
"""

    with pytest.raises(ValueError, match="byte-copy storage rasters"):
        validate_dynamic_tool_code(code, "whitebox_bad_copyfile")


def test_dynamic_tool_validator_allows_gdal_translate_reencode_for_whitebox_pipeline() -> None:
    code = """
from pathlib import Path
from app.sdk import storage, ToolResult
from osgeo import gdal
import whitebox


def main():
    work_dir = Path("work").resolve()
    src = storage.get_path("A4CZ5TJ")
    gdal.Translate(
        str(work_dir / "flowdir_d8.tif"),
        str(src),
        options=gdal.TranslateOptions(
            format="GTiff",
            creationOptions=["TILED=YES", "COMPRESS=LZW", "BIGTIFF=YES"],
        ),
    )
    wbt = whitebox.WhiteboxTools()
    wbt.set_working_dir(str(work_dir))
    status = wbt.raster_streams_to_vector("streams.tif", "flowdir_d8.tif", "streams.shp")
    return ToolResult(message="done", payload={"status": status}, artifacts=[])
"""

    validate_dynamic_tool_code(code, "whitebox_good_gdal_reencode")


def test_dynamic_tool_validator_rejects_unavailable_storage_temp_dir() -> None:
    code = """
from app.sdk import storage, ToolResult


def main():
    work_dir = storage.get_temp_dir()
    return ToolResult(message=str(work_dir), payload={}, artifacts=[])
"""

    with pytest.raises(ValueError, match="get_temp_dir"):
        validate_dynamic_tool_code(code, "bad_storage_temp_dir")


def test_dynamic_tool_validator_rejects_successful_failure_branch() -> None:
    code = """
from app.sdk import ToolResult


def main():
    rc = 0
    return ToolResult(
        message="Stream vectorization failed.",
        payload={"return_code": rc},
        artifacts=[],
    )
"""

    with pytest.raises(ValueError, match='status="FAILURE"'):
        validate_dynamic_tool_code(code, "missing_failure_status")


def test_dynamic_tool_validator_allows_explicit_failure_branch() -> None:
    code = """
from app.sdk import ToolResult


def main():
    rc = 0
    return ToolResult(
        message="Stream vectorization failed.",
        status="FAILURE",
        payload={"return_code": rc},
        artifacts=[],
    )
"""

    validate_dynamic_tool_code(code, "explicit_failure_status")
