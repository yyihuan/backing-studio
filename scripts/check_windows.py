"""以项目声明为基准，验证锁文件能在 Windows x64 上仅用二进制包解析。"""

import argparse
import subprocess
import tempfile
import tomllib
from importlib import metadata
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
TRIPLE = "x86_64-pc-windows-msvc"
TARGET = {
    "os_name": "nt",
    "sys_platform": "win32",
    "platform_system": "Windows",
    "platform_machine": "AMD64",
    "python_version": "3.12",
    "implementation_name": "cpython",
}


def uv(*args):
    subprocess.run(["uv", *args], check=True, cwd=ROOT, stdout=subprocess.DEVNULL)


def verify_install(folder: Path, expected: dict[str, str]):
    actual = {canonicalize_name(p.name): p.version for p in metadata.distributions(path=[folder])}
    if actual != expected:
        raise SystemExit(f"安装清单与解析结果不符 {sorted(expected.items() ^ actual.items())}")
    for pattern in (
        "imageio_ffmpeg/binaries/ffmpeg*.exe",
        "torch/lib/torch_cpu.dll",
        "_soundfile_data/libsndfile*.dll",
        "win32/win32job.pyd",
        "win32/win32api.pyd",
    ):
        (path,) = folder.glob(pattern)
        with path.open("rb") as file:
            file.seek(60)
            file.seek(int.from_bytes(file.read(4), "little"))
            if file.read(6) != b"PE\x00\x00\x64\x86":
                raise SystemExit(f"{path.name} 不是 Windows x64 文件")
        print("已核对 x64 文件", path.name)


def check(stage: bool = False):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    deps = [Requirement(req) for req in project["dependencies"]]
    with tempfile.TemporaryDirectory() as tmp:
        locked = Path(tmp) / "locked.txt"
        win = Path(tmp) / "windows.txt"
        uv("export", "--locked", "--no-dev", "--no-emit-project", "-o", locked)
        uv(
            "pip",
            "compile",
            "--python-version",
            TARGET["python_version"],
            "--python-platform",
            TRIPLE,
            "--only-binary=:all:",
            "--no-header",
            locked,
            "-o",
            win,
        )
        result = {
            canonicalize_name(line.split("==")[0]): line.split("==")[1].split()[0]
            for line in win.read_text("utf-8").splitlines()
            if "==" in line and line[0].isalnum()
        }
        if stage:
            folder = Path(tmp) / "deps"
            uv(
                "pip",
                "install",
                "--no-cache",
                "--target",
                folder,
                "--python-version",
                TARGET["python_version"],
                "--python-platform",
                TRIPLE,
                "--only-binary=:all:",
                "--require-hashes",
                "-r",
                locked,
            )
            verify_install(folder, result)
    needed = {canonicalize_name(d.name) for d in deps if not d.marker or d.marker.evaluate(TARGET)}
    if not needed or needed - result.keys():
        raise SystemExit(f"缺少 Windows 必需组件 {needed - result.keys()}")
    conflicts = {canonicalize_name(d.name) for d in deps} - needed
    if found := conflicts & result.keys():
        raise SystemExit(f"混入其他平台的专用组件 {found}")
    print(f"Windows x64 可解析 {len(result)} 个二进制依赖，覆盖 {len(needed)} 个直接依赖。")
    print(" ".join(f"{key}=={result[key]}" for key in sorted(needed)))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--stage", action="store_true", help="临时安装 Windows 依赖并核对版本和文件架构"
    )
    check(parser.parse_args().stage)
