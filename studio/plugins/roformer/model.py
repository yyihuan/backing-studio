"""固定 A 版的权重、配置与校验值。只有显式安装会联网。"""

import hashlib
import os
import shutil
import ssl
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

import certifi

from ...core.protocol import UserError
from ...paths import MODELS

CHECKPOINT = "bs_roformer_instrumental_resurrection_unwa.ckpt"
CONFIG = "config_bs_roformer_instrumental_resurrection_unwa.yaml"
RELEASE = "https://github.com/nomadkaraoke/python-audio-separator/releases/download/model-configs/"
DIGESTS = {
    CHECKPOINT: "16311025a5133ae6411760ccfe9e3e66b31a01d9d8bec0a03fa7ec4bedac7a15",
    CONFIG: "d28c16f35e3118c8db3b5b28320d70e3fbb7ab46ab1ff1e60e0332b1e5871ba1",
}


def verify(directory: Path = MODELS) -> None:
    for name, expected in DIGESTS.items():
        try:
            with (directory / name).open("rb") as file:
                valid = hashlib.file_digest(file, "sha256").hexdigest() == expected
        except OSError:
            valid = False
        if not valid:
            raise UserError("A 版模型缺失或校验失败。请运行模型安装程序后重试。")


def install() -> None:
    try:
        verify()
        return
    except UserError:
        pass
    MODELS.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=MODELS) as tmp:
        for name in DIGESTS:
            print(f"正在获取 {name}", flush=True)
            with (
                urlopen(
                    RELEASE + name,
                    timeout=90,
                    context=ssl.create_default_context(cafile=certifi.where()),
                ) as response,
                (Path(tmp) / name).open("wb") as f,
            ):
                shutil.copyfileobj(response, f)
        verify(Path(tmp))
        for name in DIGESTS:
            os.replace(Path(tmp) / name, MODELS / name)
    verify()
