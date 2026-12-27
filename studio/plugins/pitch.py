"""升降调插口。原调由计划直接跳过，移调一律读取浮点母带。"""

import hashlib
import os
import re
import signal
import subprocess
import sys
from pathlib import Path
from typing import Annotated

from pydantic import Field

from ..core.protocol import Context, Plugin, Result, Strict, UserError
from ..media import Semitones, validate_pcm
from ..paths import ASSETS

BIN = ASSETS / "bin"
KEYSHIFT = BIN / "KeyShift"
KEYSHIFT_SHA256 = "7d1edbf4dc58cf3423d1de8815bc85b660008de2a0e2ed9cf17e923543be061a"
PORTABLE = BIN / ("rubberband.exe" if os.name == "nt" else "rubberband")


class Shift(Strict):
    semitones: Annotated[Semitones, Field(lt=0)] | Annotated[Semitones, Field(gt=0)]


def verify_native(path: Path) -> None:
    try:
        with path.open("rb") as data:
            if hashlib.file_digest(data, "sha256").hexdigest() != KEYSHIFT_SHA256:
                raise UserError("KeyShift 版本未通过校验，请重新导入已验证的程序。")
    except OSError:
        raise UserError("无法读取 KeyShift，请检查文件权限。") from None


def native() -> bool:
    choice = os.environ.get("STUDIO_PITCH", "auto")
    if choice not in {"auto", "portable", "native"}:
        raise UserError("升降调引擎配置无效。")
    if choice == "portable":
        return False
    if sys.platform == "darwin" and KEYSHIFT.is_file():
        try:
            verify_native(KEYSHIFT)
        except UserError:
            if choice == "native":
                raise
            return False
        folders = [
            Path(p) for p in ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin", "/usr/bin")
        ]
        if os.access(KEYSHIFT, os.X_OK) and all(
            any(os.access(p / tool, os.X_OK) for p in folders)
            for tool in ("ffmpeg", "ffprobe", "afconvert")
        ):
            return True
    if choice == "native":
        raise UserError("KeyShift 需要已导入的 Mac 程序及 FFmpeg、ffprobe 和 afconvert。")
    return False


def portable_ready() -> bool:
    return (
        PORTABLE.is_file()
        and os.access(PORTABLE, os.X_OK)
        and (sys.platform != "win32" or PORTABLE.with_name("sndfile.dll").is_file())
    )


def fallback() -> bool:
    return (
        sys.platform == "darwin"
        and os.environ.get("STUDIO_PITCH", "auto") == "auto"
        and KEYSHIFT.is_file()
    )


def provision():
    if not native() and not portable_ready():
        from ..install import RUBBERBAND

        RUBBERBAND[sys.platform].install(BIN)


def engine_name(use_native: bool) -> str:
    if use_native:
        return "KeyShift · Rubber Band R3"
    if not portable_ready():
        raise UserError("缺少升降调组件。请重新启动准备工具，或选原调继续。")
    return "Rubber Band R3（KeyShift 校验或依赖未通过）" if fallback() else "Rubber Band R3"


def probe() -> str:
    return engine_name(native())


def output_lines(ctx: Context, args: list[str]):
    # 路径、系统工具错误与调试信息只在工作进程中处理。
    with subprocess.Popen(
        args,
        cwd=ctx.out,
        encoding="utf-8",
        errors="replace",
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
    ) as proc:
        # 进程组一起收到 TERM。保留读管道，让原生工具完成自己的取消和临时区清理。
        previous = signal.signal(signal.SIGTERM, lambda *_: None) if os.name == "posix" else None
        try:
            for line in proc.stdout:
                yield line.strip()
            if proc.wait():
                raise UserError("升降调未完成，请检查本机组件和磁盘空间，或用原调母带重试。")
        finally:
            if previous is not None:
                signal.signal(signal.SIGTERM, previous)


def keyshift(ctx: Context, steps: int, notes: list[str], metrics: dict):
    args = [
        str(KEYSHIFT),
        "--shift",
        f"{steps:+d}",
        str(ctx.source),
        "--out",
        str(ctx.out),
        "--wav",
    ]
    for line in output_lines(ctx, args):
        if progress := re.match(r"^(\d{1,3})%", line):
            pct = min(100, int(progress[1]))
            text = "保持原速，调整音高" if pct < 67 else "核对音高、节奏和编码"
            ctx.report(pct / 100, text)
        elif line.startswith("提示  ") and re.fullmatch(r"[\u4e00-\u9fff，。、]{1,80}", line[4:]):
            notes.append(line[4:])
        elif line.startswith("时长 "):
            if measured := re.search(r"实测 ([+-]?\d{1,2}\.\d+) 半音", line):
                metrics["measured"] = float(measured[1])
            if offset := re.search(r"起音偏差 ≤ (\d+\.\d+) ms", line):
                metrics["onset_p95_ms"] = float(offset[1])
    waves, tracks = list(ctx.out.glob("*.wav")), list(ctx.out.glob("*.m4a"))
    if len(waves) != 1 or len(tracks) != 1:
        raise UserError("未得到完整的移调母带与 M4A。")
    return waves[0], tracks[0]


def rubberband(ctx: Context, steps: int):
    # 使用相对文件名，兼容不接受 Unicode 路径参数的 Windows 音频工具。
    output = ctx.out / "shifted.wav"
    args = [
        str(PORTABLE),
        "-3",
        "--centre-focus",
        "--pitch-hq",
        "--no-threads",
        "-p",
        str(steps),
        os.path.relpath(ctx.source, ctx.out),
        output.name,
    ]
    second = False
    for line in output_lines(ctx, args):
        if "Pass 2:" in line:
            second = True
        if p := re.match(r"^(\d{1,3})%", line):
            ctx.report(
                (min(100, int(p[1])) + (100 if second else 0)) / 200,
                "保持原速，调整音高" if second else "分析原调母带",
            )
    return output, None


def shift(ctx: Context, options: Shift) -> Result:
    steps = options.semitones
    notes = []
    use_native = native()
    metrics = {"semitones": steps, "engine": engine_name(use_native)}
    ctx.report(0.0, "分析原调母带")
    if use_native:
        wave, track = keyshift(ctx, steps, notes, metrics)
    else:
        if fallback():
            notes.append("本机 KeyShift 校验或依赖未通过，本次使用 Rubber Band R3 移调。")
        wave, track = rubberband(ctx, steps)
    if validate_pcm(wave, ctx.source).subtype != "FLOAT":
        raise UserError("移调母带格式异常，已停止导出。")
    if abs(steps) >= 4:
        notes.append("变调幅度较大，请重点试听鼓点、弦乐和尾音。")
    files = [ctx.asset("master", wave)]
    if track:
        files.append(ctx.asset("m4a", track))
    return Result(version=1, files=files, metrics=metrics, notes=notes)


PLUGIN = Plugin(
    "pitch",
    "升降调",
    ("pcm", "master"),
    ("master", "m4a"),
    Shift,
    shift,
    probe=probe,
    provision=provision,
)
