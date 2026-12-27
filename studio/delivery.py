"""发布契约独立于导出插件。只把匹配用户请求并能读回的成品交给页面。"""

import math
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal

from pydantic import Field

from .core.protocol import Asset, Context, Result, Strict, UserError
from .media import RATES, aac_header_matches, read_aac, resembles, validate_pcm


class Playback(Strict):
    encoding: Literal["master", "companion"] = "master"
    seconds: float = Field(gt=0)
    rate: int = Field(gt=0)
    kbps: int = Field(ge=1)
    peak_db: float = Field(le=-1.0)
    peaks: list[Annotated[int, Field(ge=0, le=100)]] = Field(min_length=240, max_length=240)


def audit_content(ctx: Context, result: Result) -> None:
    """在可取消的工作进程内，独立回读最终交付的文件。更换导出器仍需经过此处。"""
    import soundfile as sf

    ctx.report(0.9, "核对成品与母带的各段内容")
    info = validate_pcm(ctx.source)
    data, rate = sf.read(ctx.source, dtype="float32", always_2d=True)
    files = {item.kind: item.locate(ctx.root) for item in result.files}
    with TemporaryDirectory(dir=ctx.out) as folder:
        _, encoded, peak = read_aac(files["m4a"], ctx.source, info, Path(folder) / "check.wav")
    if not resembles(encoded, data, rate, allow_gain=True):
        raise UserError("M4A 与母带内容不一致，未发布。")
    if peak > 10 ** (-1 / 20) or result.metrics.get("peak_db") != round(20 * math.log10(peak), 2):
        raise UserError("M4A 峰值检查未通过，未发布。")
    if "wav" in files:
        validate_pcm(files["wav"], ctx.source)
        wave, _ = sf.read(files["wav"], dtype="float32", always_2d=True)
        if not resembles(wave, data, rate, allow_gain=True, lossless=True):
            raise UserError("WAV 与母带内容不一致，未发布。")


def approve(root: Path, source: Asset, result: Result, *, wav: bool) -> dict:
    import soundfile as sf
    from mutagen.mp4 import MP4

    expected = {"m4a", "wav"} if wav else {"m4a"}
    if len(result.files) != len(expected) or {a.kind for a in result.files} != expected:
        raise UserError("成品格式和本次选择不一致，未发布。")
    try:
        audio = Playback.model_validate(result.metrics)
        files = {item.kind: item.locate(root) for item in result.files}
        original = sf.info(source.locate(root))
        encoded = MP4(files["m4a"]).info
        if (
            audio.rate not in RATES
            or audio.rate != original.samplerate
            or abs(audio.seconds - original.duration) > 1 / audio.rate
            or not aac_header_matches(encoded, audio.rate, audio.seconds)
            or round(encoded.bitrate / 1000) != audio.kbps
        ):
            raise UserError("成品与播放信息不符，未发布。")
        if wav:
            info = sf.info(files["wav"])
            if (
                info.format not in {"WAV", "WAVEX"}
                or info.subtype != "PCM_24"
                or info.channels != 2
                or info.samplerate != audio.rate
                or info.frames != original.frames
            ):
                raise UserError("WAV 规格与原始音轨不符，未发布。")
    except UserError:
        raise
    except Exception:
        raise UserError("成品或播放信息不完整，未发布。") from None
    return audio.model_dump()
