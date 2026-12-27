"""只在这里处理开发目录、独立包资源和系统工具的查找。"""

import os
import shutil
import sys
from pathlib import Path

from .core.protocol import UserError

ROOT = Path(__file__).resolve().parents[1]
DATA = Path(
    os.environ.get(
        "STUDIO_DATA_DIR", Path(sys.executable).parent if getattr(sys, "frozen", False) else ROOT
    )
)
ASSETS = DATA / "assets"
MODELS = ASSETS / "models"
WEB = Path(__file__).resolve().parent / "web"


def executable(name: str) -> str | None:
    filename = name + (".exe" if os.name == "nt" else "")
    candidate = ASSETS / "bin" / filename
    if candidate.is_file():
        return str(candidate)
    return shutil.which(filename)


def ffmpeg() -> str:
    if path := executable("ffmpeg"):
        return path
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except (RuntimeError, ImportError):
        raise UserError("没有找到 FFmpeg。请重新安装音频组件。") from None
