import hashlib
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf
from conftest import make_tone
from pydantic import ValidationError

from studio import catalog
from studio.core import jobs
from studio.core.protocol import Asset, UserError
from studio.plugins import pitch


@pytest.mark.parametrize("invalid", [0, -13, 13, True, 3.5, "+2"])
def test_plugin_requires_nonzero_integer(invalid):
    with pytest.raises(ValidationError):
        pitch.Shift(semitones=invalid)


def test_link_and_file_route():
    for separate in [True, False]:
        form = catalog.Submission(
            url="youtu.be/abcdefgHI_9", authorized=True, separate=separate, semitones=-2
        )
        plan = catalog.prepare(form, False)
        assert [s.plugin.key for s in plan.steps] == [
            "ytdlp",
            "decode",
            *(["roformer"] if separate else []),
            "pitch",
            "export",
        ]
        assert plan.base_after == (3 if separate else 2)
    plan = catalog.prepare(catalog.Submission(semitones=6), True)
    assert [s.plugin.key for s in plan.steps] == ["decode", "roformer", "pitch", "export"]
    assert plan.base_after == 2


def test_error_on_missing_tool_and_unverified_build(monkeypatch, tmp_path):
    monkeypatch.setenv("STUDIO_PITCH", "portable")
    monkeypatch.setattr(pitch, "PORTABLE", tmp_path / "missing")
    with pytest.raises(UserError, match="缺少"):
        pitch.probe()
    path = tmp_path / "unknown"
    path.write_bytes(b"other binary")
    with pytest.raises(UserError, match="校验"):
        pitch.verify_native(path)


def digest(path: Path):
    with path.open("rb") as data:
        return hashlib.file_digest(data, "sha256").hexdigest()


@pytest.mark.engine
async def test_retune_from_any_version_uses_original_and_preserves_encoded_output(
    tmp_path, monkeypatch
):
    """对多个衍生版本查实际采样、音高及下载文件的来源。"""
    real = jobs.run_step
    observed = {}

    async def track(plugin, request, root, progress):
        result = await real(plugin, request, root, progress)
        if request.plugin == "pitch" and len(result.files) == 2:
            observed[root.name] = digest(result.files[1].locate(root))
        return result

    monkeypatch.setattr(jobs, "run_step", track)
    service = jobs.Jobs(tmp_path)
    root = service.reserve()
    rate = 44100
    signal = make_tone(rate, seconds=3.27)
    sf.write(root / "tone.wav", signal, rate, subtype="FLOAT")
    initial = catalog.Submission(separate=False, semitones=2, wav=True)
    current = service.submit(
        root,
        "定频测试",
        2,
        False,
        catalog.prepare(initial, True),
        Asset(kind="media", file="tone.wav"),
    )
    original_id = current.id
    for steps in [2, -3, 6, 0]:
        await current.task
        assert current.status == "done", current.detail
        assert current.view()["family"] == original_id
        assert current.base.kind == "pcm"
        assert np.max(np.abs(sf.read(current.base.locate(current.root))[0] - signal)) < 2e-7
        y, sr = sf.read(current.outputs["wav"].locate(current.root))
        assert sr == rate and y.shape == signal.shape
        hz = np.abs(np.fft.rfft(y[:, 0])).argmax() * sr / len(y)
        assert hz == pytest.approx(440 * 2 ** (steps / 12), abs=0.7)
        assert current.playback["peak_db"] <= -1.0
        assert any("幅度较大" in s for s in current.notes) == (abs(steps) >= 4)
        if steps and pitch.native():
            assert current.playback["encoding"] == "companion"
            assert observed[current.id] == digest(current.outputs["m4a"].locate(current.root))
            assert current.metrics["pitch"]["measured"] == pytest.approx(steps, abs=0.12)
        else:
            assert current.playback["encoding"] == "master"
        if not steps:
            assert "pitch" not in current.metrics
            assert np.allclose(y, signal, atol=2e-7)
            break
        next_steps = {2: -3, -3: 6, 6: 0}[steps]
        plan = catalog.finish(
            [], current.base.kind, catalog.Settings(semitones=next_steps, wav=True)
        )
        child = service.reuse(current, next_steps, plan)
        service.remove(current)
        current = child
    service.remove(current)
    assert not list(tmp_path.iterdir())


def test_bad_keyshift_falls_back_only_in_auto_mode(tmp_path, monkeypatch):
    import sys

    from studio.install import RUBBERBAND

    bad = tmp_path / "KeyShift"
    bad.write_bytes(b"obsolete")
    portable = tmp_path / "rubberband"
    monkeypatch.setattr(pitch, "KEYSHIFT", bad)
    monkeypatch.setattr(pitch, "PORTABLE", portable)
    monkeypatch.setattr(pitch, "BIN", tmp_path)
    monkeypatch.setattr(sys, "platform", "darwin")
    calls = []

    class Tool:
        @staticmethod
        def install(folder):
            calls.append(folder)
            portable.write_bytes(b"fixture")
            portable.chmod(0o755)

    monkeypatch.setitem(RUBBERBAND, "darwin", Tool())
    monkeypatch.setenv("STUDIO_PITCH", "auto")
    pitch.provision()
    pitch.provision()
    assert calls == [tmp_path] and not pitch.native()
    assert "Rubber Band" in pitch.probe() and "校验" in pitch.probe()
    monkeypatch.setenv("STUDIO_PITCH", "native")
    with pytest.raises(UserError, match="校验"):
        pitch.probe()
    with pytest.raises(UserError, match="校验"):
        pitch.provision()
    monkeypatch.setenv("STUDIO_PITCH", "portable")
    assert pitch.probe() == "Rubber Band R3"


def test_windows_tool_requires_library(tmp_path, monkeypatch):
    import sys

    binary = tmp_path / "rubberband.exe"
    binary.write_bytes(b"fixture")
    binary.chmod(0o755)
    monkeypatch.setattr(pitch, "PORTABLE", binary)
    monkeypatch.setattr(sys, "platform", "win32")
    assert not pitch.portable_ready()
    (tmp_path / "sndfile.dll").write_bytes(b"fixture")
    assert pitch.portable_ready()
