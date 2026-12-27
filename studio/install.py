"""首启下载固定版本的工具，验证后仅向当前应用的 assets 写入所需文件。"""

import hashlib
import os
import shutil
import ssl
import tarfile
import zipfile
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import certifi


@dataclass(frozen=True)
class Package:
    url: str
    sha256: str
    files: tuple[str, ...]

    def extract(self, archive: Path, dest: Path) -> None:
        with archive.open("rb") as src:
            if hashlib.file_digest(src, "sha256").hexdigest() != self.sha256:
                raise ValueError("工具下载校验失败，请检查网络后重试。")
        if self.url.endswith(".zip"):
            with zipfile.ZipFile(archive) as z:
                for name in self.files:
                    (item,) = [i for i in z.infolist() if Path(i.filename).name == name]
                    with z.open(item) as src, (dest / name).open("wb") as out:
                        shutil.copyfileobj(src, out)
        else:
            with tarfile.open(archive, "r:bz2") as tar:
                for name in self.files:
                    (item,) = [i for i in tar if i.isfile() and Path(i.name).name == name]
                    with tar.extractfile(item) as src, (dest / name).open("wb") as out:
                        shutil.copyfileobj(src, out)

    def install(self, folder: Path):
        folder.mkdir(parents=True, exist_ok=True)
        print(f"正在准备 {self.files[0]}…", flush=True)
        with TemporaryDirectory(dir=folder) as tmp:
            archive = Path(tmp) / "download"
            with (
                urlopen(
                    self.url, timeout=90, context=ssl.create_default_context(cafile=certifi.where())
                ) as response,
                archive.open("wb") as out,
            ):
                shutil.copyfileobj(response, out)
            self.extract(archive, Path(tmp))
            # 先放依赖，最后发布可执行文件。
            for name in reversed(self.files):
                path = Path(tmp) / name
                if name == self.files[0]:
                    path.chmod(0o755)
                os.replace(path, folder / name)


RB = "https://breakfastquay.com/files/releases/rubberband-4.0.0-gpl-executable-"
DENO = "https://github.com/denoland/deno/releases/download/v2.9.10/deno-"
RUBBERBAND = {
    "darwin": Package(
        RB + "macos.tar.bz2",
        "0dc91509a31a94c1144436cc20e6f1d165bdab39fe125f9be7d46139921b733f",
        ("rubberband", "COPYING"),
    ),
    "win32": Package(
        RB + "windows.zip",
        "f2d47fc64dbb42f6cc62edf7933ac4fa89d8f0ef8b9cf97b6afc263a7fe05644",
        ("rubberband.exe", "sndfile.dll", "COPYING.txt"),
    ),
}
RUNTIME = {
    "darwin": Package(
        DENO + "aarch64-apple-darwin.zip",
        "ca251cc3a3e5372d6e3e45fe897f618b85b810996d23397d5c07c2581e7d0b85",
        ("deno",),
    ),
    "win32": Package(
        DENO + "x86_64-pc-windows-msvc.zip",
        "a450f28de01bcad49005eb4a1963883e871c19a0a1f642292882e5d079f3482d",
        ("deno.exe",),
    ),
}
