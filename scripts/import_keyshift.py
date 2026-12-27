"""从用户指定的已验证本机应用导入命令行工具。不修改应用或查找个人曲目。"""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from studio.plugins.pitch import BIN, KEYSHIFT, verify_native


def install(app: Path):
    if sys.platform != "darwin":
        raise SystemExit("KeyShift 仅适用于 Mac。")
    base = app.resolve(strict=True) / "Contents"
    source = base / "MacOS" / "KeyShift"
    license_file = base / "Resources" / "RubberBand-LICENSE"
    BIN.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=BIN) as scratch:
        binary = Path(scratch) / KEYSHIFT.name
        shutil.copyfile(source, binary)
        verify_native(binary)
        binary.chmod(0o755)
        result = subprocess.run(
            [binary, "--shift", "--help"],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=10,
            check=True,
        )
        if b"--wav" not in result.stdout:
            raise SystemExit("程序不支持输出浮点母带。")
        copy = Path(scratch) / license_file.name
        shutil.copyfile(license_file, copy)
        os.replace(copy, BIN / copy.name)
        os.replace(binary, KEYSHIFT)
    print("已导入并核验 KeyShift。")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    install(parser.parse_args().app)
