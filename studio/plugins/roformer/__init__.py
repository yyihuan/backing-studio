import math

from ...core.protocol import Context, Plugin, Result, Strict
from ...media import transcode, validate_pcm
from .engine import backend, infer, load_predictor
from .model import install


def restore_native(original, rate, scaled, prediction, scale):
    """从原采样率混音减去人声残差，保留未经过模型降采样的高频。"""
    import numpy as np
    from scipy.signal import resample_poly

    if rate == 44100:
        return prediction / scale
    vocal = (scaled - prediction) / scale
    divisor = math.gcd(rate, 44100)
    vocal = resample_poly(vocal, rate // divisor, 44100 // divisor, axis=0, window=("kaiser", 10.0))
    if abs(len(vocal) - len(original)) > 2:
        raise ValueError("原采样率回填长度不符")
    if len(vocal) < len(original):
        vocal = np.pad(vocal, ((0, len(original) - len(vocal)), (0, 0)))
    return original - vocal[: len(original)]


def diagnostics(original, backing, rate):
    import numpy as np

    def level(x):
        return 10 * math.log10(max(1e-20, np.mean(x * x, dtype="float64")))

    block = rate // 10
    span = len(backing) // block * block

    def energies(x):
        return np.mean(x[:span].reshape(-1, block, 2) ** 2, axis=(1, 2))

    quiet = (energies(original) > 10**-3.5) & (energies(backing) < 10**-6.5)
    starts = np.flatnonzero(np.diff(np.r_[False, quiet, False].astype(int))).reshape(-1, 2)
    gaps = [f"{a // 600}:{(a // 10) % 60:02d}" for a, b in starts if b - a >= 5]
    drop = level(original - backing) - level(original)
    notes = []
    if gaps:
        notes.append("这些位置的伴奏接近静音，建议试听 " + "、".join(gaps[:4]) + "。")
    if drop < -26:
        notes.append("去掉的声音很少，可能原本就是伴奏。建议试听确认。")
    if level(backing) - level(original) < -18:
        notes.append("分离后音量大幅降低，建议检查音源是否几乎全是人声。")
    return notes, {"removed_db": round(drop, 2), "quiet_sections": len(gaps)}


def separate(ctx: Context, _options: Strict) -> Result:
    import numpy as np
    import soundfile as sf

    name = backend()
    ctx.report(0.02, "校验并加载 A 版模型")
    config, predict = load_predictor(name)
    ctx.report(0.08, "准备 44.1 kHz 立体声音轨")
    original, rate = sf.read(ctx.source, dtype="float32", always_2d=True)
    scaled = ctx.out / "scaled.wav"
    transcode(ctx.source, scaled, "-af", "volume=0.72", "-ar", "44100", "-c:a", "pcm_f32le")
    mix, _ = sf.read(scaled, dtype="float32", always_2d=True)
    peak = max(1.0, float(np.max(np.abs(mix))))
    mix /= peak
    prediction = infer(mix, config, predict, ctx.report)
    ctx.report(0.90, "恢复原采样率，检查伴奏中的静音段")
    backing = restore_native(original, rate, mix, prediction, np.float32(0.72 / peak))
    notes, metrics = diagnostics(original, backing, rate)
    output = ctx.out / "backing.wav"
    sf.write(output, backing, rate, subtype="FLOAT")
    validate_pcm(output, ctx.source)
    scaled.unlink()
    return Result(
        version=1,
        files=[ctx.asset("master", output)],
        notes=notes,
        metrics={**metrics, "backend": name, "model": "resurrection-unwa"},
    )


def probe():
    import importlib.util

    from ...core.protocol import UserError
    from .model import verify

    verify()
    name = backend()
    package = "mlx_audio_separator" if name == "mlx" else "bs_roformer"
    if not importlib.util.find_spec(package):
        raise UserError("当前环境缺少对应的分离引擎，请重新安装。")
    return "BS-RoFormer A 版 · " + ("MLX" if name == "mlx" else "PyTorch CPU")


PLUGIN = Plugin(
    "roformer",
    "分离伴奏",
    ("pcm",),
    ("master",),
    Strict,
    separate,
    timeout=14400,
    probe=probe,
    provision=install,
)
