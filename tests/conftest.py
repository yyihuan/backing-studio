import functools
import io
import json
import socket
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import numpy as np
import pytest
import soundfile as sf
from aiohttp import web

from studio.server import TOKEN, create_app


def make_tone(rate=44100, seconds=2.0, hz=440.0, level=0.21):
    t = np.arange(round(rate * seconds)) / rate
    channel = level * np.sin(2 * np.pi * hz * t)
    return np.stack([channel, channel * 0.75], axis=1).astype(np.float32)


@pytest.fixture
def tone():
    stream = io.BytesIO()
    sf.write(stream, make_tone(), 44100, format="WAV", subtype="FLOAT")
    return stream.getvalue()


@pytest.fixture
async def live_app(tmp_path):
    root = tmp_path / "sessions"
    root.mkdir()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    host = "127.0.0.1:" + str(sock.getsockname()[1])
    app = create_app(host, root)
    runner = web.AppRunner(app, access_log=None)
    await runner.setup()
    site = web.SockSite(runner, sock)
    await site.start()
    try:
        yield "http://" + host, {"X-Studio": app[TOKEN]}, app
    finally:
        await runner.cleanup()


class Quiet(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


@pytest.fixture
def loopback_info(tmp_path, tone):
    """为下载测试提供本机合成音轨和提取器元数据，禁止访问真实平台。"""
    (tmp_path / "fixture.wav").write_bytes(tone)
    server = ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(Quiet, directory=tmp_path))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    info = tmp_path / "fixture.info.json"
    info.write_text(
        json.dumps(
            dict(
                id="test",
                title="本地测试",
                url=f"http://127.0.0.1:{server.server_port}/fixture.wav",
                extractor="fixture",
                extractor_key="Fixture",
                webpage_url="https://www.youtube.com/watch?v=abcdefgHI_9",
                protocol="http",
                ext="wav",
                vcodec="none",
                acodec="pcm_f32le",
                duration=2,
            )
        ),
        encoding="utf-8",
    )
    try:
        yield info
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
