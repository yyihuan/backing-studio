"""只分发白名单中的源码。使用固定时间戳，便于核对两次打包是否相同。"""

import hashlib
import stat
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
TOP_LEVEL = (
    ".gitignore",
    ".python-version",
    "pyproject.toml",
    "uv.lock",
    "AGENTS.md",
    "README.md",
    "启动伴奏工坊.command",
    "Start-Windows.cmd",
)
TREES = {
    "studio": {".py", ".html", ".js", ".css", ".svg"},
    "platform/macos": {".swift"},
    "scripts": {".py", ".sh"},
    "contracts": {".json"},
    "tests": {".py"},
    "docs": {".md", ".mmd", ".svg"},
}


def sources():
    for name in TOP_LEVEL:
        yield ROOT / name
    for folder, types in TREES.items():
        for file in sorted((ROOT / folder).rglob("*")):
            if file.is_file() and file.suffix in types:
                yield file


def bundle(dest):
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
    name = f"BackingStudio-{project['version']}-source.zip"
    dest.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=dest) as work:
        archive = Path(work) / name
        with ZipFile(archive, mode="x", compression=ZIP_DEFLATED) as zip:
            for path in sources():
                if path.resolve(strict=True) != path or not path.is_file():
                    raise ValueError(f"无法打包 {path.name}")
                item = ZipInfo("BackingStudio/" + path.relative_to(ROOT).as_posix())
                item.create_system = 3
                mode = 0o755 if path.suffix in {".sh", ".command"} else 0o644
                item.external_attr = (stat.S_IFREG | mode) << 16
                data = path.read_bytes()
                if str(Path.home()).encode() in data:
                    raise ValueError(f"{path.name} 含有本机用户路径")
                zip.writestr(item, data, compress_type=ZIP_DEFLATED, compresslevel=9)
        with ZipFile(archive) as zip:
            if bad := zip.testzip():
                raise ValueError(f"压缩包验证失败 {bad}")
        archive.replace(dest / name)
    digest = hashlib.sha256((dest / name).read_bytes()).hexdigest()
    (dest / (name + ".sha256")).write_text(f"{digest}  {name}\n", encoding="utf-8")
    return dest / name


if __name__ == "__main__":
    print(bundle(ROOT / "dist"))
