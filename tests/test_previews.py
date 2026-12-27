"""验证展示、取流和导出各自的边界。全部源数据均为本机合成。"""

import asyncio
import json
from dataclasses import replace

import aiohttp
import pytest
from pydantic import ValidationError

from studio import previews, server
from studio.catalog import ReviewedSubmission
from studio.core.protocol import UserError
from studio.core.source import Inspection, SourceRequest
from studio.media import MAX_BYTES, MAX_SECONDS
from studio.plugins import links
from studio.plugins.links.metadata import describe
from studio.plugins.links.sites import identify

URL = "https://youtu.be/abcdefgHI_9"
META = {"title": " 测试\n视频 ", "duration": 240, "track": "曲目", "artist": "作者"}
PURE = {"format_id": "140", "acodec": "mp4a.40.2", "vcodec": "none", "ext": "m4a"}
VIDEO = {"format_id": "18", "acodec": "opus", "vcodec": "vp9", "ext": "webm"}


def test_audio_bitrate_and_download_bytes_are_independent():
    formats = [
        {**PURE, "tbr": 127.5, "filesize": 3_900_000, "filesize_approx": 2},
        {**PURE, "format_id": "251-zh", "language": "zh", "abr": 160, "tbr": 164},
        {**PURE, "format_id": "30216", "filesize_approx": 1_920_000},
        {**PURE, "format_id": "x.1"},
        {**VIDEO, "tbr": 9000},
        {**PURE, "format_id": "drm", "has_drm": True},
        {**PURE, "format_id": "silent", "acodec": "none"},
        {**PURE, "format_id": "too-big", "filesize": MAX_BYTES + 1},
        {**PURE, "format_id": "251-zh", "abr": 180},
    ]
    song = describe(META, formats, "BiliBili", 1)
    assert song.title == "测试 视频" and song.track == "曲目" and song.artist == "作者"
    assert song.platform == "哔哩哔哩" and song.profile_index == 1
    high, mid, low, unknown = song.formats
    assert high.id == "251-zh" and high.language == "zh" and high.kbps == 160
    assert not high.kbps_estimated and high.size_bytes == 4_800_000 and high.size_estimated
    assert mid.kbps == 127.5 and mid.kbps_estimated and mid.codec == "AAC-LC"
    assert mid.size_bytes == 3_900_000 and not mid.size_estimated
    assert low.kbps == 64 and low.kbps_estimated and low.size_estimated
    assert unknown.kbps is None and unknown.size_bytes is None


def test_muxed_audio_never_uses_video_bitrate():
    tracks = [{**VIDEO, "tbr": 5000}, {**VIDEO, "format_id": "22", "abr": 96}]
    known, unknown = describe(META, tracks, "youtube", None).formats
    assert known.includes_video and known.kbps == 96 and known.size_bytes is None
    assert unknown.includes_video and unknown.kbps is None
    assert unknown.size_bytes == 150_000_000 and unknown.size_estimated
    assert describe({"title": "示例", **PURE}, [], "youtube", None).seconds is None


@pytest.mark.parametrize(
    "extra",
    [
        {"duration": MAX_SECONDS + 1},
        {"is_live": True},
        {"live_status": "is_upcoming"},
        {"title": ""},
    ],
)
def test_reject_invalid_media(extra):
    with pytest.raises(UserError):
        describe({**META, **extra}, [PURE], "youtube", None)


@pytest.mark.parametrize("value", ["bestaudio/best", "a+b", "22][id=0", "--flags", "a b", "*"])
def test_no_format_expression(value):
    with pytest.raises(ValidationError):
        links.Link(url=URL, format_id=value)
    with pytest.raises(UserError):
        describe(META, [{**PURE, "format_id": value}], "youtube", None)


def test_inspection_command_does_not_fetch_audio():
    args = links.command(identify(URL), None, inspect=True)
    assert {"--simulate", "--skip-download", "--no-check-formats"} <= set(args)
    assert not {"--no-simulate", "--dump-json", "--cookies-from-browser", "-o"} & set(args)
    assert args[-2:] == ["--", identify(URL).url]
    for arg in args:
        if arg.startswith("video:"):
            assert not any(field in arg for field in ["url", "headers", "cookies", "manifest"])


async def test_preview_is_read_only_and_submission_is_pinned(
    live_app, link_replay, transfers, loopback_info
):
    url, headers, app = live_app
    work = app[server.JOBS].directory
    fixture = json.loads(loopback_info.read_text("utf-8"))
    fixture.update(format_id="140", abr=128, http_headers={"X-Test": "private-value"})
    loopback_info.write_text(json.dumps(fixture), encoding="utf-8")
    async with aiohttp.ClientSession(base_url=url, headers=headers) as client:
        for body in [
            {"url": "file:///tmp/a"},
            {"url": URL, "profiles": ["unknown"]},
            {"url": URL, "format_id": "140"},
            {"url": URL, "url_override": "a"},
        ]:
            async with client.post("/api/inspect", json=body) as res:
                assert res.status == 400
        async with client.post(
            "/api/inspect", json={"url": URL}, headers={"X-Studio": "bad"}
        ) as res:
            assert res.status == 403
        async with client.post("/api/inspect", json={"url": URL}) as res:
            assert res.status == 200, await res.text()
            preview = await res.json()
        assert preview["target_kbps"] == 320 and preview["m4a_bytes"] == 80_000
        assert preview["source"]["formats"][0]["id"] == "140"
        assert all(
            x not in json.dumps(preview)
            for x in ("http", "private-value", "fixture.wav", "canonical_url")
        )
        assert not transfers and not app[server.JOBS].items and not list(work.iterdir())
        data = dict(
            url=URL,
            preview_id=preview["preview_id"],
            format_id="140",
            authorized=True,
            separate=False,
        )
        app[server.SCANNED].add("other")
        for change in [
            {"url": URL + "?new"},
            {"profiles": ["other"]},
            {"format_id": "999"},
            {"format_id": "best"},
            {"authorized": False},
            {"preview_id": "1" * 32},
        ]:
            async with client.post("/api/jobs", json={**data, **change}) as res:
                assert res.status == 400
        assert not transfers and not app[server.JOBS].items
        async with client.post("/api/jobs", json=data) as res:
            assert res.status == 202, await res.text()
            job = app[server.JOBS].items[(await res.json())["id"]]
        async with client.post("/api/jobs", json=data) as res:
            assert res.status == 400
        await asyncio.wait_for(job.task, timeout=40)
        assert job.status == "done", job.detail
        assert transfers == [("GET", "/fixture.wav")]


async def test_disappeared_format_never_substituted(
    live_app, link_replay, loopback_info, transfers
):
    url, headers, app = live_app
    async with aiohttp.ClientSession(base_url=url, headers=headers) as client:
        async with client.post("/api/inspect", json={"url": URL}) as res:
            preview = await res.json()
        fixture = json.loads(loopback_info.read_text("utf-8"))
        fixture["format_id"] = "replacement"
        loopback_info.write_text(json.dumps(fixture), encoding="utf-8")
        data = dict(
            url=URL,
            preview_id=preview["preview_id"],
            format_id=preview["source"]["formats"][0]["id"],
            authorized=True,
            separate=False,
        )
        async with client.post("/api/jobs", json=data) as res:
            assert res.status == 202
            job = app[server.JOBS].items[(await res.json())["id"]]
        await asyncio.wait_for(job.task, timeout=40)
        assert not transfers
        assert job.status == "failed" and "重新解析" in job.detail


async def test_expiry_limit_and_unknown_duration(tmp_path, monkeypatch):
    store = previews.Previews(tmp_path)

    async def fixture(directory, form):
        info = describe({"title": "视频"}, [PURE], "youtube", None)
        return Inspection(version=1, canonical_url=identify(form.url).url, source=info)

    monkeypatch.setattr(previews, "inspect_link", fixture)
    data = await store.create(SourceRequest(url=URL))
    assert data["m4a_bytes"] is None
    key = data["preview_id"]
    form = ReviewedSubmission(url=URL, format_id="140", preview_id=key)
    assert store.review(form).canonical_url == identify(URL).url
    store.items[key] = replace(store.items[key], expires=0)
    with pytest.raises(UserError, match="失效"):
        store.review(form)
    assert key not in store.items
    for _ in range(previews.MAX_PREVIEWS + 1):
        await store.create(SourceRequest(url=URL))
    assert len(store.items) == previews.MAX_PREVIEWS
    await store.close()
    assert not store.items


async def test_inspection_throttling_and_shutdown(tmp_path, monkeypatch):
    store = previews.Previews(tmp_path)
    entered = asyncio.Event()

    async def blocking(directory, form):
        entered.set()
        await asyncio.Event().wait()

    monkeypatch.setattr(previews, "inspect_link", blocking)
    tasks = [asyncio.create_task(store.create(SourceRequest(url=URL))) for _ in range(2)]
    await entered.wait()
    with pytest.raises(UserError, match="稍后"):
        await store.create(SourceRequest(url=URL))
    await store.close()
    results = await asyncio.gather(*tasks, return_exceptions=True)
    assert all(isinstance(result, asyncio.CancelledError) for result in results)
    assert not store.pending
