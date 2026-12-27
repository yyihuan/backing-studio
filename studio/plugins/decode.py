from ..core.protocol import Context, Plugin, Result, Strict
from ..media import RATES, transcode, validate_pcm
from ..paths import ffmpeg


def decode(ctx: Context, _options: Strict) -> Result:
    ctx.report(0.08, "读取第一条音轨")
    path = ctx.out / "source.wav"
    transcode(ctx.source, path, "-ac", "2", "-c:a", "pcm_f32le")
    info = validate_pcm(path)
    notes = []
    if info.samplerate not in RATES:
        rate = 44100 if info.samplerate % 11025 == 0 else 48000
        notes.append(f"源文件采样率为 {info.samplerate} Hz，已转换为 {rate} Hz。")
        other = ctx.out / "converted.wav"
        transcode(path, other, "-ar", str(rate), "-c:a", "pcm_f32le")
        path = other
        info = validate_pcm(path)
    return Result(
        version=1,
        files=[ctx.asset("pcm", path)],
        notes=notes,
        metrics={"rate": info.samplerate, "seconds": info.duration},
    )


PLUGIN = Plugin(
    "decode",
    "提取音频",
    ("media",),
    ("pcm",),
    Strict,
    decode,
    probe=lambda: "FFmpeg" if ffmpeg() else "",
)
