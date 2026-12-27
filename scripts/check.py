"""可移植的验证入口。默认无需外网、浏览器、模型或用户素材。"""

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def run(*argv):
    print("+", *argv, flush=True)
    subprocess.run(argv, check=True, cwd=ROOT)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", action="store_true", help="加测实际模型和移调引擎")
    parser.add_argument(
        "--browser", action="store_true", help="加测浏览器页面，需要 browser 依赖组"
    )
    parser.add_argument("--windows", action="store_true", help="检查 Windows x64 的锁定依赖")
    args = parser.parse_args()
    if args.browser:
        import playwright.async_api  # noqa: F401
    targets = ("studio", "scripts", "tests")
    run(sys.executable, "-m", "ruff", "check", *targets)
    run(sys.executable, "-m", "ruff", "format", "--check", *targets)
    if shutil.which("node"):
        for script in sorted((ROOT / "studio/web").glob("*.js")):
            run("node", "--check", str(script.relative_to(ROOT)))
    excludes = []
    if not args.engine:
        excludes.append("not engine")
    if not args.browser:
        excludes.append("not ui")
    selection = ["-m", " and ".join(excludes)] if excludes else []
    run(sys.executable, "-m", "pytest", "-q", *selection)
    if args.windows:
        run(sys.executable, "scripts/check_windows.py")


if __name__ == "__main__":
    main()
