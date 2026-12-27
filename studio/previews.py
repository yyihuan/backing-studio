"""短时保存解析结果。只能凭当前会话中刚看过的音轨清单发起制作。"""

import asyncio
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from .catalog import ReviewedSubmission, source_step
from .core.protocol import Request, UserError
from .core.runner import run_step
from .core.source import Inspection, SourceRequest
from .media import M4A_TARGET_KBPS, byte_estimate

TTL = 15 * 60
MAX_PREVIEWS = 32


@dataclass(frozen=True)
class Preview:
    request: SourceRequest
    inspection: Inspection
    expires: float


async def inspect_link(directory: Path, form: SourceRequest) -> Inspection:
    step = source_step(form.url, form.profiles, inspect=True)
    request = Request(
        version=1, plugin=step.plugin.key, folder="inspect", source=None, params=step.params
    )
    with TemporaryDirectory(dir=directory) as tmp:
        root = Path(tmp)
        result = await run_step(step.plugin, request, root, lambda _: None)
        return Inspection.model_validate_json(result.files[0].locate(root).read_bytes())


class Previews:
    def __init__(self, directory: Path):
        self.directory = directory
        self.items: dict[str, Preview] = {}
        self.pending: set[asyncio.Task] = set()

    def prune(self) -> None:
        now = time.monotonic()
        for key, item in list(self.items.items()):
            if item.expires <= now:
                del self.items[key]

    async def create(self, form: SourceRequest) -> dict:
        if len(self.pending) >= 2:
            raise UserError("已有两个链接正在解析，请稍后再试。")
        task = asyncio.create_task(inspect_link(self.directory, form))
        self.pending.add(task)
        try:
            inspection = await task
        finally:
            self.pending.discard(task)
        self.prune()
        if len(self.items) >= MAX_PREVIEWS:
            del self.items[next(iter(self.items))]
        key = secrets.token_hex(16)
        self.items[key] = Preview(form, inspection, time.monotonic() + TTL)
        source = inspection.source
        return {
            "preview_id": key,
            "source": source.model_dump(),
            "target_kbps": M4A_TARGET_KBPS,
            "m4a_bytes": byte_estimate(source.seconds, M4A_TARGET_KBPS) if source.seconds else None,
        }

    def review(self, form: ReviewedSubmission) -> Inspection:
        self.prune()
        item = self.items.get(form.preview_id)
        if (
            not item
            or item.request.url != form.url
            or item.request.profiles != form.profiles
            or not any(track.id == form.format_id for track in item.inspection.source.formats)
        ):
            raise UserError("解析结果已失效或音源选择已变更，请重新解析链接。")
        return item.inspection

    async def close(self) -> None:
        for task in self.pending:
            task.cancel()
        await asyncio.gather(*self.pending, return_exceptions=True)
        self.items.clear()
