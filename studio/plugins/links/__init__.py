import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from pydantic import Field

from ...core.protocol import Context, Plugin, Result, Strict, UserError
from ...media import MAX_SECONDS
from ...paths import executable, ffmpeg
from .profiles import Profile, discover, selected
from .sites import Target, identify, resolve


class Link(Strict):
    url: str = Field(max_length=4096)
    profiles: list[str] = Field(default_factory=list, max_length=32)


def command(target: Target, profile: Profile | None) -> list[str]:
    if getattr(sys, "frozen", False):
        path = executable("yt-dlp")
        if not path:
            raise UserError("独立包缺少 yt-dlp 组件。")
        cmd = [path]
    else:
        cmd = [sys.executable, "-m", "yt_dlp"]
    cmd.extend(
        [
            "--ignore-config",
            "--no-plugin-dirs",
            "--no-remote-components",
            "--no-cache-dir",
            "--no-playlist",
            "--playlist-items",
            "1",
            "--use-extractors",
            target.extractor,
            "--no-simulate",
            "--no-overwrites",
            "--no-mtime",
            "--no-colors",
            "--newline",
            "--socket-timeout",
            "18",
            "--retries",
            "1",
            "--fragment-retries",
            "1",
            "--match-filters",
            f"!is_live & duration <=? {MAX_SECONDS}",
            "--max-filesize",
            "2G",
            "--ffmpeg-location",
            ffmpeg(),
            "--progress",
            "--progress-delta",
            "0.5",
            "--progress-template",
            "download:STUDIO_PROGRESS %(progress._percent_str)s",
            "--print",
            "after_move:STUDIO_TITLE %(title)j",
            "--print",
            "after_move:STUDIO_FILE %(filepath)j",
            "-f",
            "bestaudio/best[acodec!=none]",
            "-o",
            "input.%(ext)s",
        ]
    )
    if deno := executable("deno"):
        cmd += ["--js-runtimes", "deno:" + deno]
    if profile:
        cmd += ["--cookies-from-browser", profile.argument]
    return [*cmd, "--", target.url]


def attempt(ctx: Context, target: Target, profile: Profile | None, work: Path):
    title, output, category = "", None, "unavailable"
    with subprocess.Popen(
        command(target, profile),
        cwd=work,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
        env={**os.environ, "PYTHONUTF8": "1", "YTDLP_NO_PLUGINS": "1"},
    ) as proc:
        for line in proc.stdout:
            prefix, _, value = line.rstrip().partition(" ")
            if prefix == "STUDIO_TITLE":
                title = str(json.loads(value))[:140]
            elif prefix == "STUDIO_FILE":
                path = work / json.loads(value)
                if (
                    path.parent.resolve() == work
                    and not path.is_symlink()
                    and path.is_file()
                    and re.fullmatch(r"input\.[a-zA-Z0-9]{1,10}", path.name)
                    and path.stat().st_size
                ):
                    output = path
            elif prefix == "STUDIO_PROGRESS":
                match = re.search(r"([0-9.]+)%", value)
                if match:
                    percent = min(100.0, float(match[1]))
                    ctx.report(percent / 100, f"正在获取音轨 · {percent:.0f}%")
            elif any(
                word in line.lower()
                for word in (
                    "cookie",
                    "403",
                    "sign in",
                    "login",
                    "not a bot",
                    "登录",
                    "会员",
                    "429",
                )
            ):
                category = "session"
            elif "timed out" in line.lower() or "network" in line.lower():
                category = "network"
        if proc.wait() == 0 and output is not None:
            return output, title, None
    return None, "", category


def download(ctx: Context, options: Link) -> Result:
    target = resolve(identify(options.url))
    chosen = selected(options.profiles)
    reasons = set()
    for i, profile in enumerate([*chosen, None]):
        if profile:
            profile = selected([profile.key])[0]
        message = f"尝试已选浏览器 {i + 1} / {len(chosen)}" if profile else "正在公开访问"
        ctx.report(0.01, message)
        with TemporaryDirectory(dir=ctx.out) as tmp:
            path, title, reason = attempt(ctx, target, profile, Path(tmp).resolve())
            if path:
                dest = ctx.out / path.name
                path.replace(dest)
                return Result(
                    version=1,
                    files=[ctx.asset("media", dest)],
                    title=title,
                    metrics={"platform": target.extractor},
                )
            reasons.add(reason)
    if "session" in reasons:
        raise UserError(
            "平台要求登录或限制访问。请在浏览器中确认能打开视频，重新选择配置，或使用本地文件。"
        )
    if "network" in reasons:
        raise UserError("连接平台失败，请检查网络或改用本地文件。")
    raise UserError("未取得音轨。请确认视频可访问、不是直播且没有超过时长或大小上限。")


def probe():
    return (
        "yt-dlp" if executable("deno") else "yt-dlp（未检测到 Deno，部分 YouTube 链接可能无法解析）"
    )


def provision():
    from ...install import RUNTIME
    from ...paths import ASSETS

    if not executable("deno"):
        RUNTIME[sys.platform].install(ASSETS / "bin")


def build(url, keys):
    try:
        target = identify(url)
    except UserError:
        return None
    return PLUGIN.bind(url=target.url, profiles=keys)


def choices():
    return [(p.key, p.label) for p in discover()]


PLUGIN = Plugin(
    "ytdlp", "获取音源", (None,), ("media",), Link, download, probe=probe, provision=provision
)
