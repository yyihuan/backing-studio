import math
import shutil
import subprocess

import numpy as np
import pytest
import soundfile as sf
from conftest import make_tone

from studio.core.protocol import Asset, Context, Request
from studio.plugins.roformer import diagnostics, infer, separate
from studio.plugins.roformer.model import verify


@pytest.mark.parametrize("frames", [11025, 111111, 441000, 749259, 750003, 990107])
def test_overlap_preserves_ends_channels_and_count(frames):
    x = np.random.default_rng(2).normal(0, 0.1, (frames, 2)).astype("float32")
    cfg = {
        "model": {"stft_hop_length": 441},
        "audio": {"sample_rate": 44100},
        "inference": {"dim_t": 1700},
    }
    y = infer(x, cfg, lambda v: v.copy(), lambda *_: None)
    assert y.shape == x.shape
    assert np.max(abs(y - x)) < 2e-7


def test_gap_alert():
    x = make_tone()
    y = x.copy()
    y[44100:] = 0
    notes, metrics = diagnostics(x, y, 44100)
    assert metrics["quiet_sections"] == 1 and "0:01" in notes[0]


def test_missing_model_fails_closed(tmp_path):
    from studio.core.protocol import UserError

    with pytest.raises(UserError, match="模型"):
        verify(tmp_path)


def synthesize_voice(tmp_path, rate):
    from scipy.signal import resample_poly

    if shutil.which("say"):
        speech = tmp_path / "test.aiff"
        subprocess.run(
            [
                "say",
                "-o",
                str(speech),
                "Test the microphone and the ring in the background. Can you hear the difference?",
            ],
            check=True,
            timeout=30,
        )
        voice, sr = sf.read(speech, dtype="float32", always_2d=True)
        g = math.gcd(rate, sr)
        voice = resample_poly(voice[:, 0], rate // g, sr // g)
        return voice
    return None


@pytest.mark.engine
def test_true_model_selected_stem(tmp_path):
    """测试信号没有旋律。系统支持时叠加离线合成讲话，额外核对声部方向。"""
    rate = 48000
    x = make_tone(rate, seconds=6, level=0.13)
    mixed = x.copy()
    spoken = None
    voice = synthesize_voice(tmp_path, rate)
    if voice is not None:
        spoken = np.zeros(len(x))
        n = min(len(x), len(voice))
        spoken[:n] = voice[:n] / np.max(np.abs(voice)) * 0.42
        mixed += spoken[:, None]
    sf.write(tmp_path / "input.wav", mixed, rate, subtype="FLOAT")
    (tmp_path / "out").mkdir()
    req = Request(
        version=1,
        folder="out",
        plugin="roformer",
        source=Asset(kind="pcm", file="input.wav"),
        params={},
    )
    result = separate(Context(tmp_path, req, lambda *_: None), None)
    data, sr = sf.read(result.files[0].locate(tmp_path))
    assert data.shape == x.shape and sr == rate
    if spoken is not None:
        coefficients = np.linalg.lstsq(
            np.column_stack([x.ravel(), np.repeat(spoken, 2)]), data.ravel(), rcond=None
        )[0]
        assert 0.8 < coefficients[0] < 1.15 and abs(coefficients[1]) < 0.12
    else:
        assert np.corrcoef(data.ravel(), x.ravel())[0, 1] > 0.95
