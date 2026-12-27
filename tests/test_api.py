import asyncio
import io
import json
import os
import sys
from urllib.parse import quote

import aiohttp
import numpy as np
import pytest
import soundfile as sf

from studio.core import runner
from studio.core.protocol import Request, UserError
from studio.plugins import decode
from studio.server import JOBS


def uploaded(options, name="原文件.mp4"):
    return {
        "Content-Type": "application/octet-stream",
        "X-Name": quote(name),
        "X-Settings": quote(json.dumps(options)),
    }


async def submit(client, data, **options):
    async with client.post("/api/jobs", headers=uploaded(options), data=data) as res:
        assert res.status == 202, await res.text()
        return (await res.json())["id"]


async def finished(app, job_id):
    job = app[JOBS].items[job_id]
    await asyncio.wait_for(asyncio.shield(job.task), timeout=60)
    return job.view()


async def test_origin_and_option_controls(live_app):
    url, headers, app = live_app
    async with aiohttp.ClientSession(base_url=url) as client:
        for h in (
            {},
            {"X-Studio": "no"},
            {**headers, "Origin": "https://example.org"},
            {**headers, "Host": "localhost.lan"},
            {**headers, "Sec-Fetch-Site": "cross-site"},
        ):
            async with client.get("/api/jobs", headers=h) as res:
                assert res.status == 403
        for params in (
            {"url": "https://example.invalid", "authorized": True},
            {
                "url": "https://youtu.be/abcdefgHI_9",
                "authorized": True,
                "profiles": ["not-scanned"],
            },
            {"url": "https://youtu.be/abcdefgHI_9"},
            {"url": "https://youtu.be/abcdefgHI_9", "authorized": True, "cmd": "anything"},
            {"semitones": 20},
            {"separate": 0},
            {"profiles": "edge"},
        ):
            async with client.post("/api/jobs", headers=headers, json=params) as res:
                assert res.status == 400
        async with client.get("/api/setup", headers=headers) as res:
            data = await res.json()
            assert "profiles" not in data and "token" not in data
        assert not app[JOBS].items


async def test_round_trip_and_new_job_survives_parent_delete(live_app, tone):
    url, headers, app = live_app
    async with aiohttp.ClientSession(base_url=url, headers=headers) as client:
        a = await submit(client, tone, separate=False, wav=True)
        data = await finished(app, a)
        assert data["status"] == "done" and data["can_reuse"]
        assert set(data["files"]) == {"m4a", "wav"}
        assert data["playback"]["peak_db"] <= -1.0
        assert data["playback"]["seconds"] == 2
        assert len(data["playback"]["peaks"]) == 240
        async with client.get(f"/media/{a}/m4a", headers={"Range": "bytes=0-9"}) as res:
            assert res.status == 206 and len(await res.read()) == 10
        async with client.get(f"/media/{a}/wav?download=1") as res:
            assert res.status == 200 and res.headers["Content-Disposition"].startswith("attachment")
            waveform = await res.read()
            assert sf.info(io.BytesIO(waveform)).subtype == "PCM_24"
        async with client.get(f"/media/{a}/pcm") as res:
            assert res.status == 404
        async with client.post(f"/api/jobs/{a}/retune", json={"semitones": 0, "wav": True}) as res:
            assert res.status == 202
            b = (await res.json())["id"]
        async with client.delete(f"/api/jobs/{a}") as res:
            assert res.status == 200
        assert not (app[JOBS].directory / a).exists()
        assert (await finished(app, b))["status"] == "done"
        async with client.get(f"/media/{b}/wav") as res:
            assert await res.read() == waveform
        async with client.get(f"/media/{a}/wav") as res:
            assert res.status == 404
        async with client.get("/api/jobs") as res:
            assert "source.bin" not in await res.text()


async def test_broken_or_silent_data_never_published(live_app):
    url, headers, app = live_app
    stream = io.BytesIO()
    sf.write(stream, np.zeros(44100), 44100, format="WAV")
    async with aiohttp.ClientSession(base_url=url, headers=headers) as client:
        for body in [stream.getvalue(), b"corrupt", b"#EXTM3U\nhttp://127.0.0.1/forbidden"]:
            jid = await submit(client, body, separate=False)
            data = await finished(app, jid)
            assert data["status"] == "failed"
            assert not data["files"] and not data["can_reuse"] and "/" not in data["detail"]
            assert not (app[JOBS].directory / jid).exists()
            async with client.get(f"/media/{jid}/m4a") as res:
                assert res.status == 404


async def test_cancel_queued_and_running_then_retry(live_app, monkeypatch, tone, tmp_path):
    url, headers, app = live_app
    marker = tmp_path / "started"
    actual = runner.self_command
    code = """import sys,subprocess,time,pathlib,os
sys.stdin.read()
child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(20)'])
pathlib.Path(sys.argv[1]).write_text(str(os.getpid())+' '+str(child.pid))
time.sleep(20)"""
    monkeypatch.setattr(runner, "self_command", lambda: [sys.executable, "-c", code, str(marker)])
    async with aiohttp.ClientSession(base_url=url, headers=headers) as client:
        a = await submit(client, tone, separate=False)
        b = await submit(client, tone, separate=False)
        async with asyncio.timeout(8):
            while not marker.exists():  # noqa: ASYNC110 - marker written by an external process
                await asyncio.sleep(0.02)
        assert app[JOBS].items[b].status == "queued"
        async with client.delete(f"/api/jobs/{a}") as res:
            assert res.status == 400
        for jid in (b, a):
            async with client.post(f"/api/jobs/{jid}/cancel") as res:
                assert (await res.json())["status"] == "cancelled"
                assert not (app[JOBS].directory / jid).exists()
        if sys.platform == "darwin":
            for pid in map(int, marker.read_text().split()):
                async with asyncio.timeout(5):
                    while True:
                        try:
                            os.kill(pid, 0)
                        except ProcessLookupError:
                            break
                        await asyncio.sleep(0.05)
        monkeypatch.setattr(runner, "self_command", actual)
        c = await submit(client, tone, separate=False)
        assert (await finished(app, c))["status"] == "done"


@pytest.mark.parametrize(
    ("script", "error"),
    [
        ("import sys;sys.stdin.read();sys.exit(3)", UserError),
        ("import sys;sys.stdin.read();print('not-json')", ValueError),
        ("import sys,time;sys.stdin.read();time.sleep(20)", UserError),
    ],
)
async def test_worker_failure_does_not_publish(tmp_path, monkeypatch, script, error):
    from dataclasses import replace

    handler = replace(decode.PLUGIN, timeout=1)
    monkeypatch.setattr(runner, "self_command", lambda: [sys.executable, "-c", script])
    req = Request(version=1, plugin="decode", folder="stage", source=None, params={})
    with pytest.raises(error):
        await runner.run_step(handler, req, tmp_path, lambda value: None)


async def test_external_navigation_only_opens_home(live_app):
    url, headers, _ = live_app
    h = {
        **headers,
        "Sec-Fetch-Site": "cross-site",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
    }
    async with aiohttp.ClientSession(base_url=url, headers=h) as client:
        async with client.get("/") as res:
            assert res.status == 200
            assert res.headers["X-Frame-Options"] == "DENY"
        for path in ("/api/jobs", "/app.js", "/media/test/m4a"):
            async with client.get(path) as res:
                assert res.status == 403


async def test_only_check_components_in_plan(live_app, tone):
    from studio.server import CONFIG

    url, headers, app = live_app
    errors = app[CONFIG]["errors"]
    errors.update(separate="模型未准备", pitch="移调不可用")
    async with aiohttp.ClientSession(base_url=url, headers=headers) as client:
        async with client.post("/api/jobs", headers=uploaded({}), data=tone) as res:
            assert res.status == 400
        job = await submit(client, tone, separate=False)
        assert (await finished(app, job))["status"] == "done"
        errors["decode"] = "解码不可用"
        async with client.post(f"/api/jobs/{job}/retune", json={"semitones": 0}) as res:
            assert res.status == 202
            assert (await finished(app, (await res.json())["id"]))["status"] == "done"
        errors["export"] = "导出不可用"
        async with client.post(f"/api/jobs/{job}/retune", json={"semitones": 0}) as res:
            assert res.status == 400
