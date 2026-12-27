"""把下载器的媒体说明转成有限的音轨清单。此处不存储流地址和请求头。"""

import math
import re

from pydantic import TypeAdapter, ValidationError

from ...core.protocol import UserError
from ...core.source import AudioOption, FormatId, SourceInfo
from ...media import MAX_BYTES, MAX_SECONDS, byte_estimate

ID = TypeAdapter(FormatId)
FIELDS = "format_id,ext,acodec,vcodec,abr,asr,tbr,filesize,filesize_approx,audio_channels,language,has_drm"
SUMMARY = "%(.{title,track,artist,uploader,channel,duration,is_live,live_status," + FIELDS + "})j"
FORMATS = "%(formats.:.{" + FIELDS + "})j"
CODECS = {
    "mp4a.40.2": "AAC-LC",
    "mp4a.40.5": "HE-AAC",
    "mp4a.40.29": "HE-AAC v2",
    "opus": "Opus",
    "vorbis": "Vorbis",
    "ec-3": "E-AC-3",
}


def label(value, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    value = re.sub(r"[\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]", " ", value)
    return " ".join(value.split())[:limit]


def number(value) -> float | None:
    if type(value) in (int, float) and 0 < value < 1e15 and math.isfinite(value):
        return float(value)
    return None


def option(raw: dict, seconds: float | None) -> AudioOption | None:
    codec = label(raw.get("acodec"), 40).lower()
    if codec in {"", "none", "null"} or raw.get("has_drm"):
        return None
    try:
        key = ID.validate_python(raw.get("format_id"))
    except ValidationError:
        return None
    mixed = raw.get("vcodec") != "none"
    exact = number(raw.get("filesize"))
    size = exact or number(raw.get("filesize_approx"))
    if exact and exact > MAX_BYTES:
        return None
    audio_rate = number(raw.get("abr"))
    total_rate = number(raw.get("tbr"))
    kbps = audio_rate
    if not mixed and not kbps:
        kbps = total_rate or (size * 8 / seconds / 1000 if size and seconds else None)
    # 含画面的文件大小是下载总量。视频总码率不能当成音频码率。
    transfer_rate = total_rate if mixed else kbps
    if size is None and seconds and transfer_rate:
        size = byte_estimate(seconds, transfer_rate)
    return AudioOption(
        id=key,
        codec=CODECS.get(codec, codec.upper()[:40]),
        container=label(raw.get("ext"), 16).upper()[:16],
        language=label(raw.get("language"), 40),
        rate=int(number(raw.get("asr")) or 0) or None,
        channels=int(number(raw.get("audio_channels")) or 0) or None,
        kbps=kbps,
        kbps_estimated=bool(kbps and not audio_rate),
        size_bytes=int(size or 0) or None,
        size_estimated=bool(size and not exact),
        includes_video=mixed,
    )


def describe(meta: dict, formats: list, platform: str, profile_index: int | None) -> SourceInfo:
    if meta.get("is_live") or meta.get("live_status") in {"is_live", "is_upcoming", "post_live"}:
        raise UserError("这条链接是直播或尚未生成回放，请选择已发布的视频。")
    seconds = number(meta.get("duration"))
    if seconds and seconds > MAX_SECONDS:
        raise UserError(f"视频长于 {MAX_SECONDS // 60} 分钟，请先截取需要的部分。")
    title = label(meta.get("title"), 240)
    if not title:
        raise UserError("未能读取视频标题，请核对链接或更换浏览器配置。")
    distinct = {}
    # 单一媒体文件可能只在顶层带有格式数据。
    for raw in formats or [meta]:
        if isinstance(raw, dict) and (item := option(raw, seconds)):
            distinct.setdefault(item.id, item)
    tracks = [item for item in distinct.values() if not item.includes_video]
    # 缺少独立音轨的平台仍支持从带画面的视频里提取，清楚标明下载量。
    if not tracks:
        tracks = list(distinct.values())
    if not tracks:
        raise UserError("没有可用的音轨。请检查视频权限、文件大小或浏览器配置。")
    # 格式按 yt-dlp 的偏好从低到高提供，同码率时保留它的优先级。
    tracks.reverse()
    tracks.sort(key=lambda x: x.kbps or 0, reverse=True)
    return SourceInfo(
        platform={"youtube": "YouTube", "BiliBili": "哔哩哔哩"}.get(platform, platform),
        title=title,
        track=label(meta.get("track"), 200),
        artist=label(meta.get("artist"), 160),
        uploader=label(meta.get("uploader") or meta.get("channel"), 160),
        seconds=seconds,
        formats=tracks[:256],
        profile_index=profile_index,
    )
