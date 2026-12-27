import math
import shutil

from ..core.protocol import Context, Plugin, Result, Strict, UserError
from ..media import M4A_TARGET_KBPS, read_aac, resembles, transcode, true_peak, validate_pcm


class Format(Strict):
    wav: bool


def peaks(data) -> list[int]:
    import numpy as np

    mono = np.max(np.abs(data), axis=1)
    bins = np.maximum.reduceat(mono, np.linspace(0, len(mono), 240, endpoint=False, dtype=int))
    return np.rint(100 * np.sqrt(bins / max(1e-8, bins.max()))).astype(int).tolist()


def encode(ctx, info, signal, peak, aac, master, check):
    import numpy as np
    import soundfile as sf

    gain = min(1.0, 10 ** (-1.5 / 20) / peak)
    for attempt in range(3):
        ctx.report(0.25, "编码高码率 M4A" if not attempt else "从母带重新调整峰值余量")
        sf.write(master, signal * np.float32(gain), info.samplerate, subtype="PCM_24")
        transcode(
            master,
            aac,
            "-c:a",
            "aac",
            "-b:a",
            f"{M4A_TARGET_KBPS}k",
            "-movie_timescale",
            str(info.samplerate),
            "-movflags",
            "+faststart",
        )
        ctx.report(0.70, "回读完整成品，核对时长与峰值")
        track, decoded, encoded_peak = read_aac(aac, master, info, check)
        if encoded_peak <= 10 ** (-1.0 / 20):
            return track, decoded, encoded_peak
        gain *= 10 ** (-1.35 / 20) / encoded_peak
        aac.unlink()
    raise UserError("编码后峰值仍然过高，已停止导出。")


def render(ctx: Context, options: Format) -> Result:
    import soundfile as sf

    ctx.report(0.05, "检测峰值，保留动态")
    info = validate_pcm(ctx.source)
    signal, _ = sf.read(ctx.source, dtype="float32", always_2d=True)
    original_peak = true_peak(signal)
    master = ctx.out / "master.wav"
    aac = ctx.out / "track.m4a"
    check = ctx.out / "decoded.wav"
    candidate = ctx.companion("m4a")
    kept = False
    notes = []
    if candidate:
        ctx.report(0.15, "校验随母带交付的 M4A")
        try:
            track, decoded, peak = read_aac(candidate, ctx.source, info, check)
            kept = max(peak, original_peak) <= 10 ** (-1.0 / 20) and resembles(
                decoded, signal, info.samplerate
            )
        except UserError:
            kept = False
        if not kept:
            notes.append("附带的 M4A 未通过校验，已从浮点母带重新编码。")
    if kept:
        shutil.copyfile(candidate, aac)
        if options.wav:
            sf.write(master, signal, info.samplerate, subtype="PCM_24")
    else:
        track, decoded, peak = encode(ctx, info, signal, original_peak, aac, master, check)
    files = [ctx.asset("m4a", aac)]
    if options.wav:
        if validate_pcm(master, ctx.source).subtype != "PCM_24":
            raise UserError("WAV 精度错误，未交付。")
        files.append(ctx.asset("wav", master))
    else:
        master.unlink(missing_ok=True)
    return Result(
        version=1,
        files=files,
        notes=notes,
        metrics={
            "encoding": "companion" if kept else "master",
            "seconds": info.duration,
            "rate": info.samplerate,
            "kbps": round(track.bitrate / 1000),
            "peak_db": round(20 * math.log10(peak), 2),
            "peaks": peaks(decoded),
        },
    )


PLUGIN = Plugin(
    "export", "导出与校验", ("pcm", "master"), ("m4a", "wav"), Format, render, accepts=("m4a",)
)
