"""按需复测整段视频。运行 python -m pytest -qs tests/long_video.py。"""

import asyncio
import os
import time

import numpy as np
import pytest
import soundfile as sf
from test_browser import expect, save, video_fixture
from test_browser import page as page
from test_signal import synthesize_voice

from studio.media import transcode
from studio.server import JOBS

RATE = 48000
SECONDS = float(os.environ.get("STUDIO_TEST_SECONDS", "247.25"))
STEPS = 5


def signal(folder):
    if not 6 <= SECONDS <= 300:
        raise ValueError("长测时长应当在 6 到 300 秒之间")
    path = folder / "input.wav"
    samples = round(RATE * SECONDS)
    voice = synthesize_voice(folder, RATE)
    if voice is not None:
        voice *= 0.37 / np.abs(voice).max()
    levels = np.exp(np.random.default_rng(28).uniform(-3.4, -0.45, 310))
    with sf.SoundFile(path, "w", samplerate=RATE, channels=2, subtype="FLOAT") as file:
        for start in range(0, samples, RATE * 10):
            t = np.arange(start, min(start + RATE * 10, samples)) / RATE
            amplitude = np.interp(t, np.arange(len(levels)) * 0.83, levels)
            tone = amplitude * np.sin(t * 440 * 2 * np.pi)
            mix = np.column_stack((tone, tone * 0.77))
            if voice is not None:
                count = min(len(t), len(voice))
                mix[:count] += voice[:count, None]
            file.write(mix.astype("float32"))
    return path


@pytest.mark.engine
@pytest.mark.ui
async def test_full_video(page, live_app, tmp_path):
    source = await asyncio.to_thread(signal, tmp_path)
    video = await video_fixture(tmp_path, source)
    await page.locator("#file").set_input_files(video)
    await page.check("#wav")
    for _ in range(STEPS):
        await page.click("#up")
    begin = time.monotonic()
    await page.click("#start")
    await expect(page.locator("#work")).to_be_visible(timeout=15000)
    (job,) = live_app[2][JOBS].items.values()
    async with asyncio.timeout(15000):
        while not job.task.done():
            print(
                f"{time.monotonic() - begin:.1f}s  {job.labels[job.index]}  {job.detail}",
                flush=True,
            )
            await asyncio.wait([job.task], timeout=30)
    assert job.status == "done", job.detail
    await expect(page.locator("#m4a")).to_have_attribute("aria-disabled", "false")
    print(f"处理用时 {time.monotonic() - begin:.2f} 秒")
    wav, encoded, decoded = [tmp_path / name for name in ("out.wav", "out.m4a", "decoded.wav")]
    await save(page, "#m4a", encoded)
    await save(page, "#wavFile", wav)
    info = sf.info(wav)
    assert info.channels == 2 and info.subtype == "PCM_24"
    assert info.samplerate == RATE and info.frames == round(RATE * SECONDS)
    await asyncio.to_thread(transcode, encoded, decoded, "-c:a", "pcm_f32le")
    assert abs(sf.info(decoded).frames - info.frames) <= 1024
    for path in [wav, decoded]:
        clip, _ = sf.read(path, start=max(0, info.frames // 2 - 6 * RATE), frames=12 * RATE)
        hz = np.argmax(abs(np.fft.rfft(clip[:, 0]))) * RATE / len(clip)
        assert hz == pytest.approx(440 * 2 ** (STEPS / 12), abs=0.5)
        print(path.name, sf.info(path).frames, f"{hz:.3f} Hz")
    print("M4A 字节数", encoded.stat().st_size, "编码来源", job.playback["encoding"])
