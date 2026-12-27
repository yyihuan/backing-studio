"""唯一的进程间协议。文件名一律相对于独占的任务目录，采用正斜杠。"""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, field_validator

type Kind = Literal["media", "pcm", "master", "m4a", "wav", "inspection"]
type Component = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,47}$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False, frozen=True)


class Asset(Strict):
    kind: Kind
    file: str = Field(max_length=256)

    @field_validator("file")
    @classmethod
    def safe_name(cls, value: str) -> str:
        if any(s in value for s in ("\\", ":", "\x00")) or PureWindowsPath(value).anchor:
            raise ValueError("文件名必须是相对路径")
        if any(
            part in {"", ".", ".."}
            or part.endswith((" ", "."))
            or any(c in '<>"|?*' or ord(c) < 32 for c in part)
            or PureWindowsPath(part).is_reserved()
            for part in value.split("/")
        ):
            raise ValueError("非法路径")
        return value

    def locate(self, root: Path) -> Path:
        path = root / self.file
        if path.resolve(strict=True) != path or not path.is_file() or path.stat().st_size == 0:
            raise ValueError("产物路径异常或文件为空")
        return path


class Request(Strict):
    version: Literal[1]
    plugin: Component
    folder: Component
    source: Asset | None
    params: dict[str, JsonValue]
    companions: list[Asset] = Field(default_factory=list, max_length=7)


class Progress(Strict):
    event: Literal["progress"] = "progress"
    fraction: float = Field(ge=0, le=1)
    message: str = Field(max_length=140)


class Result(Strict):
    event: Literal["result"] = "result"
    version: Literal[1]
    files: list[Asset] = Field(min_length=1, max_length=8)
    title: str | None = Field(default=None, max_length=140)
    notes: list[str] = Field(default_factory=list, max_length=12)
    metrics: dict[str, str | float | int | list[int]] = Field(default_factory=dict)


class Failure(Strict):
    event: Literal["error"] = "error"
    message: str = Field(max_length=360)


EVENT = TypeAdapter(Annotated[Progress | Result | Failure, Field(discriminator="event")])


class UserError(Exception):
    """仅允许经过筛选、可原样展示的文案通过这个边界。"""


@dataclass(frozen=True)
class Context:
    root: Path
    request: Request
    report: Callable[[float, str], None]

    @property
    def source(self) -> Path:
        if self.request.source is None:
            raise ValueError("此步骤没有输入文件")
        return self.request.source.locate(self.root)

    @property
    def out(self) -> Path:
        return self.root / self.request.folder

    def companion(self, kind: Kind) -> Path | None:
        return next(
            (file.locate(self.root) for file in self.request.companions if file.kind == kind), None
        )

    def asset(self, kind: Kind, path: Path) -> Asset:
        return Asset(kind=kind, file=path.relative_to(self.root).as_posix())


@dataclass(frozen=True)
class Plugin:
    key: str
    label: str
    consumes: tuple[Kind | None, ...]
    produces: tuple[Kind, ...]
    options: type[Strict]
    handler: Callable
    timeout: int = 1800
    probe: Callable[[], str] | None = None
    provision: Callable[[], None] | None = None
    accepts: tuple[Kind, ...] = ()

    def check_input(self, request: Request) -> None:
        kind = request.source.kind if request.source else None
        extras = [item.kind for item in request.companions]
        if (
            request.plugin != self.key
            or kind not in self.consumes
            or not set(extras).issubset(self.accepts)
            or len(set(extras)) != len(extras)
        ):
            raise UserError("输入文件类型与插件声明不一致。")

    def bind(self, **params: JsonValue) -> "Step":
        return Step(self, self.options.model_validate(params).model_dump(mode="json"))

    def check_result(self, request: Request, root: Path, result: Result) -> None:
        kinds = [f.kind for f in result.files]
        if (
            kinds[0] != self.produces[0]
            or not set(kinds).issubset(self.produces)
            or len(set(kinds)) != len(kinds)
        ):
            raise UserError(f"{self.label}返回的文件类型不符合契约。")
        for asset in result.files:
            if asset.locate(root).parent != root / request.folder:
                raise UserError(f"{self.label}返回了本步骤目录以外的文件。")


@dataclass(frozen=True)
class Step:
    plugin: Plugin
    params: dict[str, JsonValue]


class Registry:
    """只接受组装入口显式注册的本地插件，不加载上传目录里的代码。"""

    def __init__(
        self, *plugins: Plugin, audits: dict[str, Callable[[Context, Result], None]] | None = None
    ):
        self._audits = dict(audits or {})
        self._items: dict[str, Plugin] = {}
        for plugin in plugins:
            self.add(plugin)
        if self._audits.keys() - self._items.keys():
            raise ValueError("校验器未绑定到已注册插件")

    def check_output(self, ctx: Context, result: Result) -> None:
        name = ctx.request.plugin
        self[name].check_result(ctx.request, ctx.root, result)
        if audit := self._audits.get(name):
            audit(ctx, result)

    def add(self, plugin: Plugin) -> Self:
        if plugin.key in self._items:
            raise ValueError(f"重复插件 {plugin.key}")
        TypeAdapter(Component).validate_python(plugin.key)
        if not plugin.consumes or not plugin.produces or plugin.timeout <= 0:
            raise ValueError(f"无效的插件声明 {plugin.key}")
        self._items[plugin.key] = plugin
        return self

    def values(self) -> tuple[Plugin, ...]:
        return tuple(self._items.values())

    def __getitem__(self, name: str) -> Plugin:
        return self._items[name]


def check_chain(initial: Kind | None, steps: list[Step]) -> None:
    for step in steps:
        if initial not in step.plugin.consumes:
            raise ValueError(f"{step.plugin.key} 无法处理 {initial}")
        initial = step.plugin.produces[0]


@dataclass(frozen=True)
class Plan:
    steps: list[Step]
    # 第几个步骤结束得到可重用的原调母带。0 表示输入就是母带。
    base_after: int
    approve: Callable[[Path, Asset, Result], dict]
