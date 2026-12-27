"""使用隔离的浏览器上下文和合成信号，不读取个人浏览器数据。"""

import asyncio
import os
import sys

import numpy as np
import pytest
import soundfile as sf
from conftest import make_tone
from mutagen.mp4 import MP4

from studio import server
from studio.paths import ffmpeg

pw = pytest.importorskip("playwright.async_api")
expect = pw.expect
pytestmark = pytest.mark.ui


@pytest.fixture
async def page(live_app):
    async with pw.async_playwright() as api:
        channel = os.getenv(
            "STUDIO_TEST_BROWSER", "msedge" if sys.platform == "win32" else "chrome"
        )
        browser = await api.chromium.launch(channel=channel, headless=True)
        tab = await browser.new_page(viewport={"width": 1280, "height": 720}, locale="zh-CN")
        issues = []
        tab.on("pageerror", lambda exc: issues.append(str(exc)))
        try:
            await tab.goto(live_app[0])
            await expect(tab.locator("#online")).to_have_text("本机运行")
            yield tab
            assert not issues
        finally:
            await browser.close()


async def test_source_choices_mobile_and_reset(page, monkeypatch):
    calls = []

    def profiles():
        calls.append(1)
        return {"profile1": "Firefox · 示例配置", "profile2": "Edge · Default"}

    monkeypatch.setattr(server, "choices", profiles)
    assert not calls
    bounds = await page.locator("#start").bounding_box()
    assert bounds["y"] + bounds["height"] <= 720
    await page.click("#help")
    await expect(page.locator("#guide")).to_be_visible()
    await page.click("#close")
    await page.click("#link")
    await page.locator("#url").fill("https://youtu.be/abcdefgHI_9")
    await page.click("#start")
    await expect(page.locator("#error")).to_contain_text("确认")
    assert not calls
    await page.click("#findProfiles")
    await expect(page.locator("#profiles input")).to_have_count(2)
    await expect(page.locator("#profiles input:checked")).to_have_count(0)
    assert calls == [1]
    await page.get_by_label("Edge · Default").check()
    await expect(page.locator("#authInfo")).to_contain_text("1 项")
    await page.locator("#permit").check()
    await page.locator("#url").fill("https://youtu.be/abcdefgHI_7")
    await expect(page.locator("#permit")).not_to_be_checked()
    await expect(page.locator("#profiles input:checked")).to_have_count(0)
    await expect(page.locator("#authInfo")).to_have_text("默认公开访问")
    for width in [320, 390, 768, 804, 1366]:
        await page.set_viewport_size({"width": width, "height": 800})
        assert await page.evaluate("document.documentElement.scrollWidth<=innerWidth")
    await page.click("#reset")
    await expect(page.locator("#profiles input")).to_have_count(0)
    await page.locator("#pitch").press("End")
    await expect(page.locator("#large")).to_be_visible()
    await expect(page.locator("#up")).to_be_disabled()
    await page.click("#restore")
    await expect(page.locator("#pitch")).to_have_value("0")
    await expect(page.locator("#large")).to_be_hidden()


async def save(tab, selector, path):
    async with tab.expect_download() as delivery:
        await tab.click(selector)
    item = await delivery.value
    assert item.suggested_filename.endswith(path.suffix)
    await item.save_as(path)
    return item.suggested_filename


async def video_fixture(folder, source=None):
    path = folder / "试听 检查.mp4"
    if source is None:
        source = folder / "tone.wav"
        sf.write(source, make_tone(48000, seconds=6.0), 48000, subtype="FLOAT")
    spec = sf.info(source)
    process = await asyncio.create_subprocess_exec(
        ffmpeg(),
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"color=s=320x180:r=12:d={spec.duration}",
        "-i",
        str(source),
        "-c:v",
        "mpeg4",
        "-c:a",
        "aac",
        "-b:a",
        "256k",
        "-movie_timescale",
        str(spec.samplerate),
        str(path),
    )
    assert await process.wait() == 0
    return path


@pytest.mark.engine
async def test_video_to_backing_in_chrome(page, tmp_path):
    video = await video_fixture(tmp_path)
    await page.locator("#file").set_input_files(video)
    await page.check("#wav")
    await page.click("#start")
    await expect(page.locator("#work")).to_be_visible(timeout=10000)
    await page.reload()
    await expect(page.locator("#state")).to_have_attribute("data-state", "done", timeout=180000)
    await expect(page.locator("#track")).to_have_text(video.stem)
    await expect(page.locator("#summary")).to_contain_text("48 kHz")
    await page.click("#play")
    await expect(page.locator("#play")).to_have_attribute("aria-label", "暂停")
    await expect(page.locator("#position")).to_have_text("0:01", timeout=7000)
    await page.click("#play")
    await page.locator("#seek").press("End")
    await expect(page.locator("#seek")).to_have_value("1000")
    aac, wav = tmp_path / "original.m4a", tmp_path / "original.wav"
    assert "原调伴奏" in await save(page, "#m4a", aac)
    assert "原调伴奏" in await save(page, "#wavFile", wav)
    track = MP4(aac).info
    assert track.sample_rate == 48000 and track.channels == 2 and abs(track.length - 6) < 0.08
    assert sf.info(wav).subtype == "PCM_24"
    samples, rate = sf.read(wav)
    assert abs(len(samples) / rate - 6) < 0.03
    peak = np.abs(np.fft.rfft(samples[:, 0])).argmax() * rate / len(samples)
    assert peak == pytest.approx(440, abs=0.4)
    await page.click("#again")
    await expect(page.locator("#reuse")).to_be_visible()
    await expect(page.locator("#separation")).to_be_hidden()
    await page.click("#up")
    await page.click("#up")
    await page.click("#start")
    await expect(page.locator("#count")).to_have_text("2")
    await expect(page.locator("#state")).to_have_attribute("data-state", "done", timeout=60000)
    await expect(page.locator("#summary")).to_contain_text("升 2 半音")
    await expect(page.locator("#compare")).to_contain_text("原调")
    changed = tmp_path / "raised.wav"
    assert "升2个半音伴奏" in await save(page, "#wavFile", changed)
    shifted, rate = sf.read(changed)
    assert shifted.shape == samples.shape
    assert np.abs(np.fft.rfft(shifted[:, 0])).argmax() * rate / len(shifted) == pytest.approx(
        493.88, abs=0.5
    )
    box = await page.locator("#seek").bounding_box()
    await page.locator("#seek").click(position={"x": box["width"] * 0.4, "y": box["height"] / 2})
    await expect(page.locator("#position")).to_have_text("0:02")
    await page.click("#compare")
    await expect(page.locator("#summary")).to_contain_text("原调")
    await expect(page.locator("#position")).to_have_text("0:02")
    await page.click("#play")
    await expect(page.locator("#play")).to_have_attribute("aria-label", "暂停")
    await page.click("#compare")
    await expect(page.locator("#summary")).to_contain_text("升 2 半音")
    await expect(page.locator("#play")).to_have_attribute("aria-label", "暂停")
    await expect(page.locator("#position")).to_have_text("0:03")
    await page.click("#play")
    await page.click("#newSource")
    await page.locator("#file").set_input_files(video)
    await page.click("#start")
    await expect(page.locator("#stop")).to_be_visible()
    await page.click("#stop")
    await expect(page.locator("#state")).to_have_attribute("data-state", "cancelled", timeout=15000)
    await page.locator(".job").last.locator(".item").click()
    await expect(page.locator("#m4a")).to_have_attribute("aria-disabled", "false")
    await expect(page.locator("#count")).to_have_text("3")


@pytest.fixture
def link_replay(monkeypatch, loopback_info):
    """在测试工作进程内替换站点元数据。正常入口没有替换参数。"""
    from studio.core import runner

    shim = """
import sys
from studio.__main__ import main
from studio.plugins import links
info = sys.argv.pop(1)
original = links.command
def replay(target, profile):
    assert profile is None and target.url in {
        'https://www.youtube.com/watch?v=abcdefgHI_9',
        'https://www.bilibili.com/video/BV13x41117TL/?p=2',
    }
    args = original(target, profile)
    assert args[-2:] == ['--', target.url]
    return [*args[:-2], '--load-info-json', info]
links.command = replay
raise SystemExit(main())
"""
    monkeypatch.setattr(
        runner, "self_command", lambda: [sys.executable, "-c", shim, str(loopback_info)]
    )


async def test_link_to_audio_download(page, live_app, link_replay, tmp_path):
    await page.click("#link")
    await page.fill("#url", "https://youtu.be/abcdefgHI_9")
    await page.check("#permit")
    await page.uncheck("#separate")
    await page.click("#start")
    await expect(page.locator("#state")).to_have_attribute("data-state", "done", timeout=45000)
    await expect(page.locator("#permit")).not_to_be_checked()
    await expect(page.locator("#track")).to_have_text("本地测试")
    await expect(page.locator("#wavFile")).to_be_hidden()
    path = tmp_path / "stream.m4a"
    assert "本地测试-原调" in await save(page, "#m4a", path)
    assert MP4(path).info.length == pytest.approx(2, abs=0.05)
    (job,) = live_app[2][server.JOBS].items.values()
    assert job.metrics["ytdlp"]["platform"] == "youtube"
    assert len(job.labels) == 3 and job.base.kind == "pcm"
    page.once("dialog", lambda dialog: asyncio.create_task(dialog.accept()))
    await page.locator(".action").click()
    await expect(page.locator("#count")).to_have_text("0")
    assert not job.root.exists() and path.exists()


@pytest.mark.engine
async def test_bilibili_to_lower_backing_track(page, live_app, link_replay, tmp_path):
    await page.click("#link")
    await page.fill("#url", "https://www.bilibili.com/video/BV13x41117TL?p=2&t=74")
    await page.check("#permit")
    await page.check("#wav")
    for _ in range(3):
        await page.click("#down")
    await page.click("#start")
    await expect(page.locator("#state")).to_have_attribute("data-state", "done", timeout=300000)
    (job,) = live_app[2][server.JOBS].items.values()
    assert job.metrics["ytdlp"]["platform"] == "BiliBili"
    assert len(job.labels) == 5 and job.base.kind == "master"
    assert job.metrics["pitch"]["semitones"] == -3
    m4a, wav = tmp_path / "lower.m4a", tmp_path / "lower.wav"
    assert "降3个半音伴奏" in await save(page, "#m4a", m4a)
    assert "降3个半音伴奏" in await save(page, "#wavFile", wav)
    x, rate = sf.read(wav)
    assert rate == MP4(m4a).info.sample_rate == 44100
    assert len(x) == 2 * rate
    hz = np.argmax(np.abs(np.fft.rfft(x[:, 0]))) * rate / len(x)
    assert hz == pytest.approx(440 * 2 ** (-3 / 12), abs=0.6)
