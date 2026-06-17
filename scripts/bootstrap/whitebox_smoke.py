"""Pre-bake and verify WhiteboxTools during image builds."""

from __future__ import annotations

import os
import platform
import shutil
import stat
import time
import urllib.request
import zipfile
from pathlib import Path

import whitebox


_WHITEBOXGEO_URLS = {
    "Windows": "https://www.whiteboxgeo.com/WBT_Windows/WhiteboxTools_win_amd64.zip",
    "Darwin": "https://www.whiteboxgeo.com/WBT_Darwin/WhiteboxTools_darwin_amd64.zip",
    "Darwin-arm": "https://www.whiteboxgeo.com/WBT_Darwin/WhiteboxTools_darwin_m_series.zip",
    "Linux": "https://www.whiteboxgeo.com/WBT_Linux/WhiteboxTools_linux_amd64.zip",
    "Linux-musl": "https://www.whiteboxgeo.com/WBT_Linux/WhiteboxTools_linux_musl.zip",
}

_MIRROR_URLS = {
    "Windows": "https://github.com/giswqs/whitebox-bin/raw/master/WhiteboxTools_win_amd64.zip",
    "Darwin": "https://github.com/giswqs/whitebox-bin/raw/master/WhiteboxTools_darwin_amd64.zip",
    "Linux": "https://github.com/giswqs/whitebox-bin/raw/master/WhiteboxTools_linux_amd64.zip",
}


def _whitebox_package_dir() -> Path:
    return Path(whitebox.__file__).resolve().parent


def _platform_key(*, musl: bool = False) -> str:
    system = platform.system()
    if system == "Darwin" and platform.processor() == "arm":
        return "Darwin-arm"
    if system == "Linux" and musl:
        return "Linux-musl"
    return system


def _candidate_urls() -> list[str]:
    system_key = _platform_key()
    if system_key not in _WHITEBOXGEO_URLS:
        raise RuntimeError(f"WhiteboxTools is not supported on {platform.system()!r}.")

    urls: list[str] = [value for value in [os.getenv("WHITEBOXTOOLS_DOWNLOAD_URL")] if value]
    urls.append(_WHITEBOXGEO_URLS[system_key])
    if system_key in _MIRROR_URLS:
        urls.append(_MIRROR_URLS[system_key])
    if platform.system() == "Linux":
        urls.append(_WHITEBOXGEO_URLS["Linux-musl"])
    return urls


def _whitebox_executable() -> Path:
    ext = ".exe" if platform.system() == "Windows" else ""
    return _whitebox_package_dir() / "WBT" / f"whitebox_tools{ext}"


def _download_zip(url: str, destination: Path) -> None:
    temp_path = destination.with_suffix(destination.suffix + ".part")
    if temp_path.exists():
        temp_path.unlink()
    request = urllib.request.Request(url, headers={"User-Agent": "GriidAI-WhiteboxTools-Smoke/1.0"})
    received = 0
    with urllib.request.urlopen(request, timeout=180) as response:
        expected = int(response.headers.get("Content-Length") or 0)
        with temp_path.open("wb") as file_obj:
            while True:
                chunk = response.read(1024 * 1024)
                if not chunk:
                    break
                file_obj.write(chunk)
                received += len(chunk)
    if expected and received != expected:
        raise RuntimeError(f"Incomplete download from {url}: got {received} of {expected} bytes.")
    with zipfile.ZipFile(temp_path, "r") as zip_ref:
        bad_member = zip_ref.testzip()
        if bad_member:
            raise RuntimeError(f"Corrupt WhiteboxTools archive member: {bad_member}")
    temp_path.replace(destination)


def _safe_extract_zip(zip_path: Path, destination: Path) -> None:
    destination = destination.resolve()
    with zipfile.ZipFile(zip_path, "r") as zip_ref:
        for member in zip_ref.infolist():
            target = (destination / member.filename).resolve()
            if destination not in target.parents and target != destination:
                raise RuntimeError(f"Unsafe path in WhiteboxTools archive: {member.filename}")
        zip_ref.extractall(destination)


def _chmod_executables() -> None:
    package_dir = _whitebox_package_dir()
    ext = ".exe" if platform.system() == "Windows" else ""
    targets = [_whitebox_executable(), package_dir / f"whitebox_tools{ext}"]
    runner = package_dir / "WBT" / ("whitebox_runner.exe" if platform.system() == "Windows" else "whitebox_runner")
    if runner.exists():
        targets.append(runner)
    root_runner = package_dir / ("whitebox_runner.exe" if platform.system() == "Windows" else "whitebox_runner")
    if root_runner.exists():
        targets.append(root_runner)
    plugins_dir = package_dir / "plugins"
    if plugins_dir.exists() and platform.system() != "Windows":
        targets.extend(path for path in plugins_dir.iterdir() if path.is_file() and path.suffix.lower() != ".json")
    for target in targets:
        if target.exists() and platform.system() != "Windows":
            target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def _copy_root_executables() -> None:
    package_dir = _whitebox_package_dir()
    ext = ".exe" if platform.system() == "Windows" else ""
    for name in (f"whitebox_tools{ext}", f"whitebox_runner{ext}"):
        source = package_dir / "WBT" / name
        if source.exists():
            shutil.copy2(source, package_dir / name)


def _install_from_zip(zip_path: Path) -> None:
    package_dir = _whitebox_package_dir()
    _safe_extract_zip(zip_path, package_dir)
    extracted_dir = package_dir / zip_path.name.replace(".zip", "").replace("musl", "amd64")
    source_wbt = extracted_dir / "WBT"
    target_wbt = package_dir / "WBT"
    if not source_wbt.exists():
        matches = list(package_dir.glob("WhiteboxTools*/WBT"))
        if matches:
            source_wbt = matches[0]
            extracted_dir = source_wbt.parent
    if not source_wbt.exists() and target_wbt.exists():
        source_wbt = target_wbt
        extracted_dir = None
    if not source_wbt.exists():
        raise RuntimeError(f"WhiteboxTools archive did not contain a WBT directory: {zip_path}")
    if source_wbt != target_wbt:
        if target_wbt.exists():
            shutil.rmtree(target_wbt)
        shutil.move(str(source_wbt), str(target_wbt))
    for name in ("img", "plugins"):
        source = target_wbt / name
        destination = package_dir / name
        if source.exists():
            if destination.exists():
                shutil.rmtree(destination)
            shutil.copytree(source, destination)
    if extracted_dir is not None and extracted_dir.exists():
        shutil.rmtree(extracted_dir)
    _copy_root_executables()
    zip_path.unlink(missing_ok=True)
    (package_dir / "testdata").mkdir(exist_ok=True)
    _chmod_executables()


def _remove_partial_whitebox_downloads() -> None:
    package_dir = _whitebox_package_dir()
    for name in (
        "WBT",
        "img",
        "plugins",
        "whitebox_tools",
        "whitebox_runner",
        "WhiteboxTools_win_amd64.zip",
        "WhiteboxTools_darwin_amd64.zip",
        "WhiteboxTools_darwin_m_series.zip",
        "WhiteboxTools_linux_amd64.zip",
        "WhiteboxTools_linux_musl.zip",
    ):
        target = package_dir / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    for partial in package_dir.glob("WhiteboxTools_*.zip.part"):
        partial.unlink()


def _ensure_whitebox_tools_installed(url: str) -> None:
    if _whitebox_executable().exists():
        _copy_root_executables()
        _chmod_executables()
        (_whitebox_package_dir() / "testdata").mkdir(exist_ok=True)
        return
    archive_path = _whitebox_package_dir() / Path(url).name
    print(f"Downloading WhiteboxTools binary from {url}", flush=True)
    _download_zip(url, archive_path)
    _install_from_zip(archive_path)


def _verify_whitebox_tools() -> tuple[str, int]:
    wbt = whitebox.WhiteboxTools()
    wbt.verbose = False
    version = str(wbt.version())
    tools = wbt.list_tools()
    if "WhiteboxTools" not in version:
        raise RuntimeError(f"Unexpected WhiteboxTools version output: {version!r}")
    if not isinstance(tools, dict) or len(tools) <= 400:
        raise RuntimeError(f"Unexpected WhiteboxTools tool list: {tools!r}")
    return version.strip(), len(tools)


def main() -> None:
    last_error: Exception | None = None
    urls = _candidate_urls()
    for attempt in range(1, 7):
        url = urls[(attempt - 1) % len(urls)]
        try:
            if attempt > 1:
                _remove_partial_whitebox_downloads()
            if "musl" in url and os.name != "nt":
                os.environ["WBT_LINUX"] = "MUSL"
            _ensure_whitebox_tools_installed(url)
            version, tool_count = _verify_whitebox_tools()
            print(version)
            print(f"WhiteboxTools tools available: {tool_count}")
            return
        except Exception as exc:
            last_error = exc
            print(f"WhiteboxTools smoke attempt {attempt} failed: {exc!r}", flush=True)
            time.sleep(attempt * 5)
    raise RuntimeError(f"WhiteboxTools smoke failed after retries: {last_error!r}")


if __name__ == "__main__":
    main()
