from pathlib import Path
from urllib.error import HTTPError

import pytest

from studio.core.protocol import Context, Request, UserError
from studio.plugins import links
from studio.plugins.links import profiles, sites
from studio.plugins.links.profiles import Profile


@pytest.mark.parametrize(
    ("value", "canonical"),
    [
        ("youtu.be/abcdefgHI_9?t=8", "https://www.youtube.com/watch?v=abcdefgHI_9"),
        ("youtube.com/shorts/abcdefgHI_9?list=test", "https://www.youtube.com/watch?v=abcdefgHI_9"),
        ("m.youtube.com/watch?list=x&v=abcdefgHI_9", "https://www.youtube.com/watch?v=abcdefgHI_9"),
        (
            "www.bilibili.com/video/BV13x41117TL?p=2&t=73",
            "https://www.bilibili.com/video/BV13x41117TL/?p=2",
        ),
        ("https://b23.tv/123X", "https://b23.tv/123X"),
    ],
)
def test_normalize(value, canonical):
    assert sites.identify(value).url == canonical


@pytest.mark.parametrize(
    "url",
    [
        "file:///private/test",
        "https://youtube.com.a.invalid/watch?v=abcdefgHI_9",
        "https://www.youtube.com:8443/watch?v=abcdefgHI_9",
        "https://other@youtube.com/watch?v=abcdefgHI_9",
        "localhost:1123",
        "https://www.youtube.com/playlist?list=x",
        "b23.tv/x/../z",
        "https://127.0.0.1/video/BV13x41117TL",
        "www.youtube.com\\@other/watch?v=abcdefgHI_9",
    ],
)
def test_no_generic_fallback(url):
    with pytest.raises(UserError):
        sites.identify(url)


def test_short_link_does_not_follow_other_hosts(monkeypatch):
    seen = []

    class Stub:
        def open(self, req, **kwargs):
            seen.append(req.full_url)
            raise HTTPError(
                req.full_url, 302, "Redirect", {"Location": "https://127.0.0.1/private"}, None
            )

    monkeypatch.setattr(sites, "build_opener", lambda *args: Stub())
    with pytest.raises(UserError):
        sites.resolve(sites.identify("b23.tv/a"))
    assert seen == ["https://b23.tv/a"]


@pytest.mark.parametrize(
    ("platform", "path"),
    [
        ("win32", "AppData/Local/Microsoft/Edge Dev/User Data/Default/Network/Cookies"),
        ("darwin", "Library/Application Support/Microsoft Edge Dev/Default/Cookies"),
    ],
)
def test_discovery_only_checks_metadata(monkeypatch, tmp_path, platform, path):
    profile = tmp_path / path
    profile.parent.mkdir(parents=True)
    profile.touch()
    monkeypatch.setattr(Path, "open", lambda *args, **kwargs: pytest.fail("意外读取配置内容"))
    result = profiles.discover(tmp_path, platform)
    assert len(result) == 1 and result[0].label == "Edge Dev · Default"
    assert str(tmp_path) not in result[0].key


def test_profiles_are_explicit(monkeypatch):
    a, b = Profile("A", "firefox:/demo/one"), Profile("B", "edge:/demo/two")
    target = sites.identify("youtu.be/abcdefgHI_9")
    assert "--cookies-from-browser" not in links.command(target, None)
    monkeypatch.setattr(profiles, "discover", lambda: [a, b])
    assert profiles.selected([b.key, b.key]) == [b]
    with pytest.raises(UserError):
        profiles.selected(["edge:/anything"])
    args = links.command(target, b)
    assert args[args.index("--cookies-from-browser") + 1] == b.argument and a.argument not in args
    assert args[-2:] == ["--", target.url]
    assert {
        "--no-plugin-dirs",
        "--ignore-config",
        "--no-playlist",
        "--no-remote-components",
    } <= set(args)


def test_fallback_is_scoped(tmp_path, monkeypatch):
    picks = [Profile("A", "firefox:/one"), Profile("B", "firefox:/two")]
    monkeypatch.setattr(profiles, "discover", lambda: picks)
    seen = []

    def attempt(ctx, target, p, folder, **options):
        seen.append(p)
        if p is not None:
            (folder / "partial").touch()
            return None, "", "session"
        path = folder / "input.m4a"
        path.write_bytes(b"dummy")
        return path, "fixture", None

    monkeypatch.setattr(links, "attempt", attempt)
    request = Request(version=1, folder="receive", plugin="ytdlp", source=None, params={})
    ctx = Context(tmp_path, request, lambda *args: None)
    ctx.out.mkdir()
    out = links.download(
        ctx, links.Link(url="youtu.be/abcdefgHI_9", profiles=[p.key for p in reversed(picks)])
    )
    assert seen == [picks[1], picks[0], None]
    assert [x.name for x in ctx.out.iterdir()] == ["input.m4a"]
    assert "/one" not in out.model_dump_json()


def test_real_ytdlp_with_loopback_media(tmp_path, monkeypatch, tone, loopback_info):
    """只替换提取器元数据。生产参数、进度协议、实际 HTTP 取流和最终文件验收照常执行。"""
    info = loopback_info
    original = links.command

    def replay(target, profile, **options):
        assert profile is None
        return [*original(target, profile, **options)[:-2], "--load-info-json", str(info)]

    monkeypatch.setattr(links, "command", replay)
    request = Request(version=1, folder="stage", plugin="ytdlp", source=None, params={})
    ctx = Context(tmp_path, request, lambda *args: None)
    ctx.out.mkdir()
    result = links.download(ctx, links.Link(url="youtu.be/abcdefgHI_9"))
    assert result.title == "本地测试"
    assert result.files[0].locate(tmp_path).read_bytes() == tone


def test_known_browser_engines_cover_current_ytdlp():
    from yt_dlp.cookies import SUPPORTED_BROWSERS

    chromium = {entry[0] for entry in profiles.BROWSERS}
    assert chromium | {"firefox", "safari", "opera"} == set(SUPPORTED_BROWSERS)
