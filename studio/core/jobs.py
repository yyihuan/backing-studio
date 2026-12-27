"""任务持有自己的文件和状态。更换处理算法无需变更排队、取消或清理逻辑。"""

import asyncio
import re
import secrets
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from .protocol import Asset, Plan, Progress, Request, UserError
from .runner import run_step

ACTIVE = {"queued", "running", "stopping"}
MAX_PENDING = 6


def title_for_file(title: str) -> str:
    clean = re.sub(r'[\x00-\x1f\x7f/\\:*?"<>|\u202a-\u202e\u2066-\u2069]', "", title)
    return clean.strip(" .")[:64] or "音轨"


@dataclass
class Job:
    root: Path
    title: str
    semitones: int
    separate: bool
    labels: list[str]
    family: str = ""
    status: str = "queued"
    detail: str = "等待处理"
    index: int = 0
    fraction: float = 0
    base: Asset | None = None
    notes: list[str] = field(default_factory=list)
    base_notes: tuple[str, ...] = ()
    metrics: dict = field(default_factory=dict)
    outputs: dict[str, Asset] = field(default_factory=dict)
    task: asyncio.Task | None = None
    cleanup: asyncio.Task | None = None
    playback: dict | None = None

    @property
    def id(self) -> str:
        return self.root.name

    def progress(self, update: Progress) -> None:
        self.detail = update.message
        self.fraction = update.fraction

    def filename(self, kind: str) -> str:
        key = (
            "原调"
            if not self.semitones
            else (("升" if self.semitones > 0 else "降") + str(abs(self.semitones)) + "个半音")
        )
        return f"{self.title}-{key}{'伴奏' if self.separate else ''}.{kind}"

    def view(self) -> dict:
        files = {}
        if self.status == "done":
            for kind, asset in self.outputs.items():
                files[kind] = {
                    "name": self.filename(kind),
                    "bytes": asset.locate(self.root).stat().st_size,
                }
        return dict(
            id=self.id,
            family=self.family or self.id,
            title=self.title,
            semitones=self.semitones,
            separate=self.separate,
            labels=self.labels,
            status=self.status,
            detail=self.detail,
            index=self.index,
            fraction=self.fraction,
            notes=self.notes,
            metrics=self.metrics,
            playback=self.playback,
            files=files,
            can_reuse=self.base is not None and self.status not in ACTIVE,
        )


class Jobs:
    def __init__(self, directory: Path):
        self.directory = directory.resolve()
        self.items: dict[str, Job] = {}
        self._capacity = asyncio.Semaphore(1)

    def reserve(self) -> Path:
        if sum(job.status in ACTIVE for job in self.items.values()) >= MAX_PENDING:
            raise UserError("队列已满，请先等待或取消一个任务。")
        path = self.directory / secrets.token_hex(16)
        path.mkdir(mode=0o700)
        return path

    def submit(
        self,
        root: Path,
        title: str,
        semitones: int,
        separate: bool,
        plan: Plan,
        initial: Asset | None,
        inherited: tuple[str, ...] = (),
        family: str = "",
    ) -> Job:
        if root.name in self.items:
            raise UserError("该任务已存在。")
        job = Job(
            root,
            title_for_file(title),
            semitones,
            separate,
            [s.plugin.label for s in plan.steps],
            family=family or root.name,
            notes=list(inherited),
            base_notes=inherited,
        )
        if plan.base_after == 0:
            job.base = initial
        self.items[job.id] = job
        job.task = asyncio.create_task(self._run(job, plan, initial))
        return job

    def reuse(self, parent: Job, semitones: int, plan: Plan) -> Job:
        if not parent.base or parent.status in ACTIVE:
            raise UserError("原调母带尚不可用。")
        source = parent.base.locate(parent.root)
        root = self.reserve()
        try:
            # 不用硬链接。即使后续插件原地写入，新版本也不会破坏父任务。
            dest = root / "original.wav"
            shutil.copyfile(source, dest)
            return self.submit(
                root,
                parent.title,
                semitones,
                parent.separate,
                plan,
                Asset(kind=parent.base.kind, file=dest.name),
                inherited=parent.base_notes,
                family=parent.family or parent.id,
            )
        except BaseException:
            shutil.rmtree(root, ignore_errors=True)
            raise

    @staticmethod
    def _prune(job: Job) -> None:
        if job.status == "cancelled" or not job.base:
            job.base = None
            shutil.rmtree(job.root, ignore_errors=True)
            return
        keep = {job.base.file, *(a.file for a in job.outputs.values())}
        for path in job.root.rglob("*"):
            if path.is_file() and path.relative_to(job.root).as_posix() not in keep:
                path.unlink(missing_ok=True)

    @staticmethod
    async def _working_copy(job: Job, base: Asset) -> Asset:
        # 保留重做的母带，允许后处理工具在自己的副本上原地工作。
        dest = job.root / "working.wav"
        task = asyncio.create_task(asyncio.to_thread(shutil.copyfile, base.locate(job.root), dest))
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            # 线程不会随协程取消。等它关掉文件再清理目录。
            await asyncio.gather(task, return_exceptions=True)
            raise
        return Asset(kind=base.kind, file=dest.name)

    async def _run(self, job: Job, plan: Plan, current: Asset | None) -> None:
        async with self._capacity:
            try:
                job.status = "running"
                companions = []
                for i, step in enumerate(plan.steps):
                    job.index, job.fraction, job.detail = i, 0, step.plugin.label
                    if i == plan.base_after and current is not None:
                        current = await self._working_copy(job, current)
                    request = Request(
                        version=1,
                        plugin=step.plugin.key,
                        folder=f"stage-{i}",
                        params=step.params,
                        source=current,
                        companions=[a for a in companions if a.kind in step.plugin.accepts],
                    )
                    result = await run_step(step.plugin, request, job.root, job.progress)
                    if result.title:
                        job.title = title_for_file(result.title)
                    if i + 1 == len(plan.steps):
                        job.playback = plan.approve(job.root, current, result)
                    else:
                        job.metrics[step.plugin.key] = result.metrics
                    job.notes.extend(result.notes)
                    current, *companions = result.files
                    if i + 1 == plan.base_after:
                        job.base = current
                        job.base_notes = tuple(job.notes)
                    if i + 1 == len(plan.steps):
                        job.outputs = {a.kind: a for a in result.files}
                job.fraction, job.status, job.detail = 1.0, "done", "已完成"
            except asyncio.CancelledError:
                job.status, job.detail = "cancelled", "已取消"
            except UserError as exc:
                job.status, job.detail = "failed", str(exc)
            except Exception as exc:
                job.status, job.detail = (
                    "failed",
                    f"任务未完成（{type(exc).__name__}），请检查运行环境。",
                )
            finally:
                try:
                    self._prune(job)
                except OSError:
                    job.notes.append("部分临时文件仍被占用，退出应用时会再次清理。")

    async def _settle_cancel(self, job: Job) -> None:
        await asyncio.gather(job.task, return_exceptions=True)
        if job.status == "stopping":
            job.status, job.detail = "cancelled", "已取消"
            self._prune(job)

    async def cancel(self, job: Job) -> None:
        if job.cleanup is None:
            if job.status not in ACTIVE:
                return
            job.status, job.detail = "stopping", "正在停止"
            job.task.cancel()
            job.cleanup = asyncio.create_task(self._settle_cancel(job))
        # 网络请求提前断开、重复点击和应用退出共用同一个清理任务。
        await asyncio.shield(job.cleanup)

    def remove(self, job: Job) -> None:
        if job.status in ACTIVE:
            raise UserError("请先取消正在处理的任务。")
        if job.root.exists():
            shutil.rmtree(job.root)
        self.items.pop(job.id, None)

    async def close(self) -> None:
        await asyncio.gather(*(self.cancel(j) for j in list(self.items.values())))
