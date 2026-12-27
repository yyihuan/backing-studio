"""组装入口。插件只能在这里相遇，核心任务执行器不需要识别网站或算法。"""

from functools import partial

from pydantic import Field

from .core.protocol import Kind, Plan, Registry, Step, Strict, UserError, check_chain
from .delivery import approve, audit_content
from .media import Semitones
from .plugins import decode, export, links, pitch, roformer

SOURCES = (links,)
ROLES = {
    "decode": decode.PLUGIN,
    "separate": roformer.PLUGIN,
    "pitch": pitch.PLUGIN,
    "export": export.PLUGIN,
}


def assemble(sources, roles) -> Registry:
    return Registry(
        *(s.PLUGIN for s in sources),
        *roles.values(),
        audits={roles["export"].key: audit_content},
    )


REGISTRY = assemble(SOURCES, ROLES)


def choices():
    return dict(pair for provider in SOURCES for pair in provider.choices())


class Settings(Strict):
    semitones: Semitones = 0
    wav: bool = False


class Submission(Settings):
    separate: bool = True
    url: str = Field(default="", max_length=4096)
    authorized: bool = False
    profiles: list[str] = Field(default_factory=list, max_length=32)


def finish(steps: list[Step], initial: Kind | None, settings: Settings) -> Plan:
    base_after = len(steps)
    if settings.semitones:
        if "pitch" not in ROLES:
            raise UserError("升降调组件尚未安装，可选择原调。")
        steps.append(ROLES["pitch"].bind(semitones=settings.semitones))
    steps.append(ROLES["export"].bind(wav=settings.wav))
    check_chain(initial, steps)
    return Plan(steps, base_after, partial(approve, wav=settings.wav))


def prepare(form: Submission, upload: bool) -> Plan:
    if bool(form.url) == upload:
        raise UserError("请选择一个本地文件或填写一条视频链接。")
    if upload and (form.profiles or form.authorized):
        raise UserError("本地处理无需浏览器授权。")
    steps = []
    if not upload:
        if not form.authorized:
            raise UserError("请先确认有权下载此内容。")
        for provider in SOURCES:
            step = provider.build(form.url, form.profiles)
            if step is not None:
                steps.append(step)
                break
        else:
            raise UserError("未识别该链接，请粘贴单条 B 站或 YouTube 视频链接。")
    steps.append(ROLES["decode"].bind())
    if form.separate:
        steps.append(ROLES["separate"].bind())
    return finish(steps, "media" if upload else None, form)
