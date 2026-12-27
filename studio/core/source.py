"""音源提供方共享的解析契约。仅传给页面需要展示的字段和可选的音轨标识。"""

from typing import Annotated, Literal

from pydantic import Field

from .protocol import Strict

FormatId = Annotated[str, Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,79}$")]
SourceUrl = Annotated[str, Field(min_length=1, max_length=4096)]
ProfileKeys = Annotated[list[str], Field(max_length=32)]


class SourceRequest(Strict):
    url: SourceUrl
    profiles: ProfileKeys = Field(default_factory=list)


class AudioOption(Strict):
    id: FormatId
    codec: str = Field(max_length=40)
    container: str = Field(max_length=16)
    language: str = Field(default="", max_length=40)
    rate: int | None = Field(default=None, gt=0)
    channels: int | None = Field(default=None, gt=0)
    kbps: float | None = Field(default=None, gt=0)
    kbps_estimated: bool = False
    size_bytes: int | None = Field(default=None, gt=0)
    size_estimated: bool = False
    includes_video: bool = False


class SourceInfo(Strict):
    platform: str = Field(min_length=1, max_length=40)
    title: str = Field(min_length=1, max_length=240)
    track: str = Field(default="", max_length=200)
    artist: str = Field(default="", max_length=160)
    uploader: str = Field(default="", max_length=160)
    seconds: float | None = Field(default=None, gt=0)
    formats: list[AudioOption] = Field(min_length=1, max_length=256)
    profile_index: int | None = Field(default=None, ge=0, lt=32)


class Inspection(Strict):
    version: Literal[1]
    # 重定向已展开。制作时使用解析时的规范地址，无需二次信任短链接。
    canonical_url: SourceUrl
    source: SourceInfo
