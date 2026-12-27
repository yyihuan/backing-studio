"""只检查标准位置的文件是否存在。登录信息始终由 yt-dlp 的原生接口处理。"""

import hashlib
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from ...core.protocol import UserError


@dataclass(frozen=True)
class Profile:
    label: str
    argument: str
    identity: tuple[tuple[int, int], ...] = ()

    @property
    def key(self) -> str:
        return hashlib.sha256(
            os.fsencode(self.argument) + repr(self.identity).encode()
        ).hexdigest()[:24]


# 引擎名、显示名、macOS Application Support、Windows LocalAppData
BROWSERS = (
    ("edge", "Edge Dev", "Microsoft Edge Dev", "Microsoft/Edge Dev/User Data"),
    ("edge", "Edge", "Microsoft Edge", "Microsoft/Edge/User Data"),
    ("edge", "Edge Beta", "Microsoft Edge Beta", "Microsoft/Edge Beta/User Data"),
    ("edge", "Edge Canary", "Microsoft Edge Canary", "Microsoft/Edge SxS/User Data"),
    ("chrome", "Chrome", "Google/Chrome", "Google/Chrome/User Data"),
    ("chrome", "Chrome Beta", "Google/Chrome Beta", "Google/Chrome Beta/User Data"),
    ("chrome", "Chrome Dev", "Google/Chrome Dev", "Google/Chrome Dev/User Data"),
    ("chrome", "Chrome Canary", "Google/Chrome Canary", "Google/Chrome SxS/User Data"),
    ("brave", "Brave", "BraveSoftware/Brave-Browser", "BraveSoftware/Brave-Browser/User Data"),
    ("chromium", "Chromium", "Chromium", "Chromium/User Data"),
    ("vivaldi", "Vivaldi", "Vivaldi", "Vivaldi/User Data"),
    ("whale", "Whale", "Naver/Whale", "Naver/Naver Whale/User Data"),
)


def discover(home: Path | None = None, platform: str = sys.platform) -> list[Profile]:
    is_windows = platform == "win32"
    real = home is None
    home = home or Path.home()
    local = home / ("AppData/Local" if is_windows else "Library/Application Support")
    roaming = home / "AppData/Roaming" if is_windows else local
    if is_windows and real:
        local = Path(os.environ.get("LOCALAPPDATA", local))
        roaming = Path(os.environ.get("APPDATA", roaming))
    found: list[Profile] = []

    def identity(path: Path) -> tuple[int, int]:
        if path.resolve(strict=True) != path or path.is_symlink() or path.is_junction():
            raise ValueError("浏览器目录经过重定向")
        info = path.stat()
        return info.st_dev, info.st_ino

    def check(path: Path, engine: str, label: str, names=("Cookies", "Network/Cookies")):
        try:
            if "::" in str(path):
                return
            markers = [identity(path)]
            for name in names:
                db = path / name
                if db.is_file():
                    markers.append(identity(db))
            if len(markers) > 1:
                found.append(Profile(label, f"{engine}:{path}", tuple(markers)))
        except (OSError, ValueError, RuntimeError):
            pass

    def directories(parent: Path):
        try:
            identity(parent)
            return sorted(p for p in parent.iterdir() if p.is_dir())
        except (OSError, ValueError, RuntimeError):
            return []

    for engine, label, mac, win in BROWSERS:
        for path in directories(local / (win if is_windows else mac)):
            check(path, engine, f"{label} · {path.name}")
    firefox = roaming / ("Mozilla/Firefox/Profiles" if is_windows else "Firefox/Profiles")
    for path in directories(firefox):
        check(path, "firefox", f"Firefox · {path.name}", ("cookies.sqlite",))
    opera = roaming / ("Opera Software/Opera Stable" if is_windows else "com.operasoftware.Opera")
    check(opera, "opera", "Opera")
    for path in directories(opera):
        if path.name != "Network":
            check(path, "opera", f"Opera · {path.name}")
    if platform == "darwin":
        # 不主动触发 Safari 的系统权限提示。只列出已能访问的标准配置。
        for loc in ["Library/Cookies", "Library/Containers/com.apple.Safari/Data/Library/Cookies"]:
            path = home / loc / "Cookies.binarycookies"
            try:
                if path.is_file() and not path.is_symlink():
                    found.append(Profile("Safari", f"safari:{path}", (identity(path),)))
                    break
            except (OSError, ValueError, RuntimeError):
                pass
    return found


def selected(keys: list[str]) -> list[Profile]:
    if not keys:
        return []
    available = {p.key: p for p in discover()}
    try:
        return [available[k] for k in dict.fromkeys(keys)]
    except KeyError:
        raise UserError("浏览器配置已变化，请重新查找并勾选。") from None
