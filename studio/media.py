"""跨插件共享的无损 PCM 读写、采样率和解码检查。"""

import subprocess
from pathlib import Path
from typing import Annotated

from pydantic import Field

from .core.protocol import UserError
from .paths import ffmpeg

Semitones = Annotated[int, Field(ge=-12, le=12)]
MAX_SECONDS = 30 * 60
MAX_BYTES = 2 * 1024**3
M4A_TARGET_KBPS = 320


def byte_estimate(seconds: float, kbps: float) -> int:
    return max(1, round(seconds * kbps * 1000 / 8))


RATES = (44100, 48000)
# 只解析媒体容器。排除会跟随外部文件、网络地址的播放列表和脚本。
FORMATS = "mov,mp4,m4a,3gp,3g2,mj2,mp3,flac,wav,aac,matroska,webm,ogg,avi,asf,mpeg,mpegts,aiff,ape,wv,caf,flv,amr,ac3,eac3,opus"


def transcode(source: Path, dest: Path, *output_options: str) -> None:
    result = subprocess.run(
        [
            ffmpeg(),
            "-nostdin",
            "-hide_banner",
            "-v",
            "error",
            "-xerror",
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            FORMATS,
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-map_metadata",
            "-1",
            "-map_chapters",
            "-1",
            "-vn",
            "-sn",
            "-dn",
            "-t",
            str(MAX_SECONDS + 1),
            *output_options,
            "-n",
            str(dest),
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        timeout=900,
        check=False,
    )
    if result.returncode or not dest.is_file():
        raise UserError("无法完整解码或写入音频。请检查音轨、文件完整性以及可用空间。")


def validate_pcm(path: Path, reference: Path | None = None, tolerance: int = 0):
    import numpy as np
    import soundfile as sf

    with sf.SoundFile(path) as audio:
        if audio.channels != 2 or not audio.frames:
            raise UserError("没有可处理的立体声音轨。")
        if audio.frames > MAX_SECONDS * audio.samplerate:
            raise UserError(f"单次处理上限为 {MAX_SECONDS // 60} 分钟，请先截取需要的部分。")
        if audio.frames < audio.samplerate * 0.25:
            raise UserError("音频不足 0.25 秒，无法可靠处理。")
        if reference is not None:
            expected = sf.info(reference)
            if (
                audio.samplerate != expected.samplerate
                or abs(audio.frames - expected.frames) > tolerance
            ):
                raise UserError("处理后的时长或采样率不一致，已阻止导出。")
        peak = 0.0
        for block in audio.blocks(blocksize=262144, dtype="float32"):
            if not np.isfinite(block).all():
                raise UserError("音轨包含无效采样。")
            peak = max(peak, float(np.max(np.abs(block))))
        if peak < 1e-6:
            raise UserError("音轨几乎完全静音，未生成空白成品。请检查音源或关闭去人声。")
    return sf.info(path)


def true_peak(signal):
    """4 倍过采样估计真峰值。相邻块留边，避免块边缘制造假峰。"""
    import numpy as np
    from scipy.signal import resample_poly

    largest = 0.0
    for start in range(0, len(signal), 262144):
        end = min(start + 262144, len(signal))
        lo = max(0, start - 128)
        samples = resample_poly(signal[lo : end + 128], 4, 1, axis=0)
        largest = max(largest, float(np.abs(samples[4 * (start - lo) : 4 * (end - lo)]).max()))
    return largest


def aac_header_matches(track, rate: int, seconds: float) -> bool:
    # MP4 的媒体时长可能包含编码器预留的起始和末尾采样。另行回读检查有效帧数。
    return (
        track.channels == 2
        and track.codec.startswith("mp4a.40.2")
        and track.sample_rate == rate
        and abs(track.length - seconds) <= 4096 / rate
    )


def read_aac(aac, reference, info, check):
    import soundfile as sf
    from mutagen import MutagenError
    from mutagen.mp4 import MP4

    try:
        track = MP4(aac).info
    except (MutagenError, ValueError):
        raise UserError("无法读取 M4A 音轨。") from None
    if not aac_header_matches(track, info.samplerate, info.duration):
        raise UserError("导出音轨格式或时长异常，未交付该文件。")
    try:
        transcode(aac, check, "-c:a", "pcm_f32le")
        validate_pcm(check, reference, tolerance=1024)
        data, _ = sf.read(check, dtype="float32", always_2d=True)
        return track, data, true_peak(data)
    finally:
        check.unlink(missing_ok=True)


def resembles(decoded, signal, rate: int, *, allow_gain=False, lossless=False) -> bool:
    """比较同一母带与成品。除全曲误差外，逐段检查局部缺失和不匹配。"""
    import numpy as np

    size = min(len(decoded), len(signal))
    if size == 0:
        return False
    expected, actual = signal[:size], decoded[:size]

    def energy(x):
        return float(np.einsum("ij,ij->", x, x, dtype=np.float64))

    total = energy(expected)
    if total <= 0:
        return False
    # 编码前可以统一衰减以留出峰值余量，不能按分段各自调整。
    gain = (energy(actual) / total) ** 0.5 if allow_gain else 1.0
    if gain <= 0 or gain > 1.08:
        return False
    # 给 AAC 在弱音与静音附近的编码噪声留余量。
    floor = max(1e-8, total * gain**2 / expected.size * 1e-4)
    error = 0.0
    step = rate // 10
    for start in range(0, size, step):
        part = slice(start, start + step)
        ref = expected[part] * np.float32(gain)
        diff = actual[part] - ref
        if lossless:
            if np.max(np.abs(diff)) > 2e-6:
                return False
            continue
        local = energy(diff)
        if local > 0.65 * energy(ref) + floor * ref.size:
            # 瞬态正好位于边界时，AAC 可能把少量能量扩散到相邻的安静区间。
            nearby = expected[max(0, start - 1024) : start + step + 1024]
            if local > 0.002 * energy(nearby) * gain**2:
                return False
        error += local
    return lossless or error < total * gain**2 * 0.2
