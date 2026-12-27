"""站点适配只识别、规范化单条链接。不要把未识别地址传给通用提取器。"""

import re
from dataclasses import dataclass
from urllib.error import HTTPError, URLError
from urllib.parse import SplitResult, parse_qs, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from ...core.protocol import UserError


@dataclass(frozen=True)
class Target:
    url: str
    extractor: str


def youtube(u: SplitResult) -> Target | None:
    parts = u.path.strip("/").split("/")
    video = ""
    if u.hostname == "youtu.be" and len(parts) == 1:
        video = parts[0]
    elif u.hostname in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com"}:
        if parts == ["watch"]:
            video = parse_qs(u.query).get("v", [""])[0]
        elif len(parts) == 2 and parts[0] in {"shorts", "embed", "live"}:
            video = parts[1]
    if re.fullmatch(r"[A-Za-z0-9_-]{11}", video):
        return Target(f"https://www.youtube.com/watch?v={video}", "youtube")
    return None


def bilibili(u: SplitResult) -> Target | None:
    parts = u.path.strip("/").split("/")
    if u.hostname == "b23.tv" and len(parts) == 1 and re.fullmatch("[A-Za-z0-9]{1,32}", parts[0]):
        return Target("https://b23.tv/" + parts[0], "b23")
    if (
        u.hostname in {"bilibili.com", "www.bilibili.com", "m.bilibili.com"}
        and len(parts) == 2
        and parts[0] == "video"
        and re.fullmatch(r"BV[A-Za-z0-9]{10}|av[0-9]+", parts[1])
    ):
        page = parse_qs(u.query).get("p", [""])[0]
        suffix = f"?p={page}" if re.fullmatch("[1-9][0-9]{0,5}", page) else ""
        return Target(f"https://www.bilibili.com/video/{parts[1]}/{suffix}", "BiliBili")
    return None


SITES = (youtube, bilibili)


def identify(raw: str) -> Target:
    value = raw.strip()
    if not value or len(value) > 4096 or any(c in value for c in "\n\t\r\\"):
        raise UserError("请粘贴一条完整的视频链接。")
    try:
        u = urlsplit(value if "://" in value else "https://" + value)
        if u.scheme not in {"http", "https"} or not u.hostname or u.netloc.lower() != u.hostname:
            raise ValueError
        for parse in SITES:
            if target := parse(u):
                return target
    except ValueError:
        pass
    raise UserError("请使用单条 B 站或 YouTube 视频链接，暂不支持播放列表和其他站点。")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def resolve(target: Target) -> Target:
    if target.extractor != "b23":
        return target
    opener = build_opener(_NoRedirect())
    for _ in range(3):
        try:
            with opener.open(Request(target.url), timeout=10):
                break
        except HTTPError as exc:
            with exc:
                location = exc.headers.get("Location")
                if exc.code not in (301, 302, 303, 307, 308) or not location:
                    break
                target = identify(urljoin(target.url, location))
                if target.extractor == "BiliBili":
                    return target
                if target.extractor != "b23":
                    break
        except (TimeoutError, URLError):
            break
    raise UserError("无法安全展开 B 站短链，请粘贴视频页面的完整链接。")
