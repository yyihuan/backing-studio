import json
import os
import re
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

from ...core.protocol import Context, Plugin, Result, UserError
from ...core.source import FormatId, Inspection, SourceRequest
from ...media import MAX_BYTES, MAX_SECONDS
from ...paths import executable, ffmpeg
from .metadata import FORMATS, SUMMARY, describe, label
from .profiles import Profile, discover, selected
from .sites import Target, identify, resolve


class Link(SourceRequest):
    format_id: FormatId | None = None


def command(
    target: Target, profile: Profile | None, *, inspect: bool = False, format_id: str | None = None
) -> list[str]:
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
            "--no-colors",
            "--newline",
            "--socket-timeout",
            "18",
            "--retries",
            "1",
            "--fragment-retries",
            "1",
            "--ffmpeg-location",
            ffmpeg(),
        ]
    )
    if inspect:
        cmd += [
            "--simulate",
            "--skip-download",
            "--no-check-formats",
            "--print",
            f"video:STUDIO_METADATA {SUMMARY}",
            "--print",
            f"video:STUDIO_FORMATS {FORMATS}",
        ]
    else:
        # 仅使用经过契约校验的编号，用全等过滤器避免把编号当成选择表达式。
        selector = (
            f"b*[format_id={format_id}][acodec!=none]"
            if format_id
            else "bestaudio/best[acodec!=none]"
        )
        cmd += [
            "--no-simulate",
            "--no-overwrites",
            "--no-mtime",
            "--match-filters",
            f"!is_live & duration <=? {MAX_SECONDS}",
            "--max-filesize",
            str(MAX_BYTES),
            "--progress",
            "--progress-delta",
            "0.5",
            "--progress-template",
            "download:STUDIO_PROGRESS %(progress._percent_str)s",
            "--print",
            "after_move:STUDIO_TITLE %(title)j",
            "--print",
            "after_move:STUDIO_FILE %(filepath)j",
            "--print",
            "after_move:STUDIO_FORMAT %(format_id)j",
            "-f",
            selector,
            "-o",
            "input.%(ext)s",
        ]
    if deno := executable("deno"):
        cmd += ["--js-runtimes", "deno:" + deno]
    if profile:
        cmd += ["--cookies-from-browser", profile.argument]
    return [*cmd, "--", target.url]


def attempt(
    ctx: Context,
    target: Target,
    profile: Profile | None,
    work: Path,
    *,
    inspect: bool,
    format_id: str | None,
    profile_index: int | None,
) -> tuple[Path | None, str, str | None]:
    title, output, category = "", None, "unavailable"
    metadata, formats, actual = None, None, None
    with subprocess.Popen(
        command(target, profile, inspect=inspect, format_id=format_id),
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
            if prefix == "STUDIO_METADATA" and inspect:
                metadata = json.loads(value)
            elif prefix == "STUDIO_FORMATS" and inspect:
                formats = json.loads(value)
            elif prefix == "STUDIO_FORMAT":
                actual = json.loads(value)
            elif prefix == "STUDIO_TITLE":
                title = label(json.loads(value), 140)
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
            elif "requested format is not available" in line.lower():
                category = "format"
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
        if proc.wait() == 0:
            if inspect:
                if isinstance(metadata, dict) and isinstance(formats, list):
                    info = describe(metadata, formats, target.extractor, profile_index)
                    receipt = Inspection(version=1, canonical_url=target.url, source=info)
                    output = work / "source.json"
                    output.write_text(receipt.model_dump_json(), encoding="utf-8")
                    return output, info.title[:140], None
            elif output is not None:
                if format_id and actual != format_id:
                    return None, "", "format"
                return output, title, None
    return None, "", category


def obtain(ctx: Context, options: SourceRequest, *, inspect: bool) -> Result:
    target = resolve(identify(options.url))
    chosen = selected(options.profiles)
    reasons = set()
    for i, profile in enumerate([*chosen, None]):
        if profile:
            profile = selected([profile.key])[0]
        message = f"尝试已选浏览器 {i + 1} / {len(chosen)}" if profile else "正在公开访问"
        ctx.report(0.01, message)
        with TemporaryDirectory(dir=ctx.out) as tmp:
            path, title, reason = attempt(
                ctx,
                target,
                profile,
                Path(tmp).resolve(),
                inspect=inspect,
                format_id=options.format_id if isinstance(options, Link) else None,
                profile_index=i if profile else None,
            )
            if path:
                dest = ctx.out / path.name
                path.replace(dest)
                return Result(
                    version=1,
                    files=[ctx.asset("inspection" if inspect else "media", dest)],
                    title=title,
                    metrics={"platform": target.extractor},
                )
            reasons.add(reason)
    if "format" in reasons:
        raise UserError("所选音轨已不可用，请重新解析链接并选择音轨。")
    if "session" in reasons:
        raise UserError(
            "平台要求登录或限制访问。请在浏览器中确认能打开视频，重新选择配置，或使用本地文件。"
        )
    if "network" in reasons:
        raise UserError("连接平台失败，请检查网络或改用本地文件。")
    raise UserError("未取得音轨。请确认视频可访问、不是直播且没有超过时长或大小上限。")


def inspect_source(ctx: Context, options: SourceRequest) -> Result:
    return obtain(ctx, options, inspect=True)


def download(ctx: Context, options: Link) -> Result:
    return obtain(ctx, options, inspect=False)


def probe():
    return (
        "yt-dlp" if executable("deno") else "yt-dlp（未检测到 Deno，部分 YouTube 链接可能无法解析）"
    )


def provision():
    from ...install import RUNTIME
    from ...paths import ASSETS

    if not executable("deno"):
        RUNTIME[sys.platform].install(ASSETS / "bin")


def build(url, keys, *, inspect=False, format_id=None):
    try:
        target = identify(url)
    except UserError:
        return None
    if inspect:
        return INSPECT.bind(url=target.url, profiles=keys)
    return PLUGIN.bind(url=target.url, profiles=keys, format_id=format_id)


def choices():
    return [(p.key, p.label) for p in discover()]


INSPECT = Plugin(
    "ytdlp-inspect",
    "解析链接",
    (None,),
    ("inspection",),
    SourceRequest,
    inspect_source,
    timeout=100,
)
PLUGIN = Plugin(
    "ytdlp", "获取音源", (None,), ("media",), Link, download, probe=probe, provision=provision
)
