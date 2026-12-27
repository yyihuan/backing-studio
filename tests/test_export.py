import numpy as np
import pytest
import soundfile as sf
from conftest import make_tone

from studio.core.protocol import Asset, Context, Request, UserError
from studio.media import transcode
from studio.plugins import decode, export


@pytest.mark.parametrize("variant", ["aligned", "wrong-audio", "muted-middle", "broken"])
def test_auxiliary_track_checked_before_reusing(tmp_path, tone, variant):
    base = tmp_path / "base.wav"
    encoded = tmp_path / "input.m4a"
    if variant == "broken":
        encoded.write_bytes(b"bad")
    else:
        sample = make_tone(hz=415 if variant == "wrong-audio" else 440)
        if variant == "muted-middle":
            sample[39690:48510] = 0
        sf.write(base, sample, 44100, subtype="FLOAT")
        transcode(base, encoded, "-c:a", "aac", "-b:a", "320k")
    base.write_bytes(tone)
    req = Request(
        version=1,
        plugin="export",
        folder="result",
        source=Asset(kind="master", file="base.wav"),
        params={"wav": True},
        companions=[Asset(kind="m4a", file="input.m4a")],
    )
    ctx = Context(tmp_path, req, lambda *_: None)
    ctx.out.mkdir()
    export.PLUGIN.check_input(req)
    result = export.render(ctx, export.Format(wav=True))
    delivered = result.files[0].locate(tmp_path)
    assert (delivered.read_bytes() == encoded.read_bytes()) == (variant == "aligned")
    assert bool(result.notes) == (variant != "aligned")
    assert result.metrics["encoding"] == ("companion" if variant == "aligned" else "master")
    assert np.allclose(sf.read(result.files[1].locate(tmp_path))[0], make_tone(), atol=2e-7)
    assert base.read_bytes() == tone


def test_companions_have_to_be_declared_and_unique():
    item = Asset(kind="m4a", file="prior/item.m4a")
    req = Request(
        version=1,
        plugin="export",
        folder="next",
        source=Asset(kind="master", file="prior/base.wav"),
        params={"wav": False},
        companions=[item, item],
    )
    with pytest.raises(UserError):
        export.PLUGIN.check_input(req)
    with pytest.raises(UserError):
        decode.PLUGIN.check_input(
            Request(
                version=1,
                plugin="decode",
                folder="decode",
                params={},
                source=Asset(kind="media", file="media.bin"),
                companions=[item],
            )
        )


@pytest.mark.parametrize("replace_file", ["m4a", "wav", "peak", None])
def test_replacing_exporter_cannot_skip_content_check(tmp_path, tone, replace_file):
    from dataclasses import replace

    from studio.catalog import assemble

    (tmp_path / "base.wav").write_bytes(tone)
    req = Request(
        version=1,
        plugin="other",
        folder="final",
        source=Asset(kind="master", file="base.wav"),
        params={"wav": True},
    )
    ctx = Context(tmp_path, req, lambda *_: None)
    ctx.out.mkdir()

    def substituted(context, options):
        result = export.render(context, options)
        wrong = context.out / "wrong.wav"
        sf.write(wrong, make_tone(hz=415), 44100, subtype="PCM_24")
        if replace_file == "m4a":
            aac = result.files[0].locate(tmp_path)
            aac.unlink()
            transcode(wrong, aac, "-c:a", "aac", "-b:a", "320k")
        elif replace_file == "wav":
            wrong.replace(result.files[1].locate(tmp_path))
        elif replace_file == "peak":
            result.metrics["peak_db"] = -90.0
        return result

    alt = replace(export.PLUGIN, key="other", handler=substituted)
    registry = assemble([], {"export": alt})
    result = registry["other"].handler(ctx, alt.options.model_validate(req.params))
    if replace_file is None:
        registry.check_output(ctx, result)
    else:
        with pytest.raises(UserError, match="内容不一致|峰值检查"):
            registry.check_output(ctx, result)


@pytest.mark.parametrize("rate", [44100, 48000])
def test_transients_at_silent_window_edges_are_preserved(tmp_path, rate):
    from studio.catalog import REGISTRY

    signal = np.zeros((round(3.1459 * rate), 2), dtype="float32")
    signal[rate : rate + 4] = 0.75
    signal[-20:] = -0.1
    sf.write(tmp_path / "base.wav", signal, rate, subtype="FLOAT")
    req = Request(
        version=1,
        plugin="export",
        folder="out",
        source=Asset(kind="master", file="base.wav"),
        params={"wav": True},
    )
    ctx = Context(tmp_path, req, lambda *_: None)
    ctx.out.mkdir()
    result = export.render(ctx, export.Format(wav=True))
    REGISTRY.check_output(ctx, result)
