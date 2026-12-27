"""构建到项目的 build，安装进当前用户的 Applications，运行时保持项目目录独立。"""

import argparse
import os
import plistlib
import shutil
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from studio.plugins.pitch import KEYSHIFT, verify_native
from studio.plugins.roformer import model
from studio.runtime import runtime_lock

ROOT = Path(__file__).resolve().parents[1]
APPLICATIONS = Path.home() / "Applications"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]["version"]


@dataclass(frozen=True)
class MacApp:
    name: str
    identifier: str
    state: Path
    side_by_side: bool = False


def variant(side_by_side: bool = False) -> MacApp:
    support = Path.home() / "Library" / "Application Support"
    return MacApp(
        "伴奏工坊" + (f" {VERSION}" if side_by_side else "") + ".app",
        "local.backingstudio.launcher" + (".v" + VERSION.replace(".", "-") if side_by_side else ""),
        support / ("BackingStudio" + (f"-{VERSION}" if side_by_side else "")),
        side_by_side,
    )


def copy_asset(app: MacApp, source: Path, folder: str):
    dest = app.state / "assets" / folder
    dest.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest) as scratch:
        path = Path(scratch) / source.name
        shutil.copy2(source, path)
        os.replace(path, dest / path.name)


def check(app: MacApp, path: Path):
    if path.is_symlink():
        raise SystemExit("目标路径为符号链接，未覆盖。")
    with (path / "Contents/Info.plist").open("rb") as info:
        meta = plistlib.load(info)
        if (
            meta.get("CFBundleIdentifier") != app.identifier
            or meta.get("StudioDataFolder", "BackingStudio") != app.state.name
        ):
            raise SystemExit("已有同名的其他程序，未覆盖。")
    subprocess.run(["codesign", "--verify", "--strict", str(path)], check=True)


def install(app: MacApp):
    if sys.platform != "darwin":
        raise SystemExit("此入口仅用于 Mac。")
    with runtime_lock(app.state, installing=True):
        _replace(app)


def _replace(app: MacApp):
    built = ROOT / "build" / app.name
    target = APPLICATIONS / app.name
    if target.exists() or target.is_symlink():
        check(app, target)
    flags = ["--side-by-side"] if app.side_by_side else []
    subprocess.run(["bash", "scripts/build_macos.sh", *flags], cwd=ROOT, check=True)
    check(app, built)
    APPLICATIONS.mkdir(exist_ok=True)
    if model.MODELS.is_dir():
        model.verify()
        for filename in model.DIGESTS:
            copy_asset(app, model.MODELS / filename, "models")
        model.verify(app.state / "assets" / "models")
    if KEYSHIFT.exists():
        verify_native(KEYSHIFT)
        copy_asset(app, KEYSHIFT.with_name("RubberBand-LICENSE"), "bin")
        copy_asset(app, KEYSHIFT, "bin")
        verify_native(app.state / "assets" / "bin" / KEYSHIFT.name)
    # 目标目录中的临时副本通过校验才替换本程序。失败时复原前一份。
    with TemporaryDirectory(dir=APPLICATIONS) as stage:
        update = Path(stage) / app.name
        backup = Path(stage) / "previous.app"
        shutil.copytree(built, update, symlinks=True)
        check(app, update)
        if target.exists():
            target.rename(backup)
        try:
            update.rename(target)
        except BaseException:
            if backup.exists():
                backup.rename(target)
            raise
    print("已安装", target)
    print("模型与本地环境", app.state)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--side-by-side", action="store_true", help="按版本分开应用和数据目录，保留当前会话"
    )
    parser.add_argument("--build-settings", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    app = variant(args.side_by_side)
    if args.build_settings:
        print(app.name, app.identifier, app.state.name, VERSION, sep="|")
    else:
        install(app)
