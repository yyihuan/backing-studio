"""构建到项目的 build，安装进当前用户的 Applications，运行时保持项目目录独立。"""

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from studio.plugins.pitch import KEYSHIFT, verify_native
from studio.plugins.roformer import model
from studio.runtime import runtime_lock

ROOT = Path(__file__).resolve().parents[1]
APPLICATIONS = Path.home() / "Applications"
STATE = Path.home() / "Library" / "Application Support" / "BackingStudio"
NAME = "伴奏工坊.app"
IDENTIFIER = "local.backingstudio.launcher"


def copy_asset(source: Path, folder: str):
    dest = STATE / "assets" / folder
    dest.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest) as scratch:
        path = Path(scratch) / source.name
        shutil.copy2(source, path)
        os.replace(path, dest / path.name)


def check(path: Path):
    if path.is_symlink():
        raise SystemExit("目标路径为符号链接，未覆盖。")
    with (path / "Contents/Info.plist").open("rb") as info:
        if plistlib.load(info).get("CFBundleIdentifier") != IDENTIFIER:
            raise SystemExit("已有同名的其他程序，未覆盖。")
    subprocess.run(["codesign", "--verify", "--strict", str(path)], check=True)


def install():
    if sys.platform != "darwin":
        raise SystemExit("此入口仅用于 Mac。")
    with runtime_lock(STATE, installing=True):
        _replace()


def _replace():
    built = ROOT / "build" / NAME
    target = APPLICATIONS / NAME
    if target.exists() or target.is_symlink():
        check(target)
    subprocess.run(["bash", "scripts/build_macos.sh"], cwd=ROOT, check=True)
    check(built)
    APPLICATIONS.mkdir(exist_ok=True)
    if model.MODELS.is_dir():
        model.verify()
        for filename in model.DIGESTS:
            copy_asset(model.MODELS / filename, "models")
        model.verify(STATE / "assets" / "models")
    if KEYSHIFT.exists():
        verify_native(KEYSHIFT)
        copy_asset(KEYSHIFT.with_name("RubberBand-LICENSE"), "bin")
        copy_asset(KEYSHIFT, "bin")
        verify_native(STATE / "assets" / "bin" / KEYSHIFT.name)
    # 目标目录中的临时副本通过校验才替换本程序。失败时复原前一份。
    with TemporaryDirectory(dir=APPLICATIONS) as stage:
        update = Path(stage) / NAME
        backup = Path(stage) / "previous.app"
        shutil.copytree(built, update, symlinks=True)
        check(update)
        if target.exists():
            target.rename(backup)
        try:
            update.rename(target)
        except BaseException:
            if backup.exists():
                backup.rename(target)
            raise
    print("已安装", target)
    print("模型与本地环境", STATE)


if __name__ == "__main__":
    install()
