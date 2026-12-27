"""阶段进程的传输、超时、取消与结果验收。此处不依赖任何音频工具。"""

import asyncio
import os
import sys
from collections.abc import Callable
from pathlib import Path

from .process_group import ProcessGroup
from .protocol import EVENT, Failure, Plugin, Progress, Request, Result, UserError


def self_command() -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, "-m", "studio"]


async def run_step(
    plugin: Plugin, request: Request, root: Path, report: Callable[[Progress], None]
) -> Result:
    folder = root / request.folder
    folder.mkdir(mode=0o700)
    temporary = {name: str(folder) + os.sep for name in ("TMPDIR", "TMP", "TEMP")}
    starting = asyncio.create_task(
        asyncio.create_subprocess_exec(
            *self_command(),
            "--worker",
            str(root),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
            start_new_session=os.name != "nt",
            env={**os.environ, **temporary},
        )
    )
    try:
        proc = await asyncio.shield(starting)
    except asyncio.CancelledError:
        # 取消可能碰上系统刚创建进程、还没交回句柄的时刻。
        await ProcessGroup(await starting).stop()
        raise
    group = ProcessGroup(proc)
    terminal = None
    try:
        group.bind()
        async with asyncio.timeout(plugin.timeout):
            proc.stdin.write(request.model_dump_json().encode())
            await proc.stdin.drain()
            proc.stdin.close()
            async for line in proc.stdout:
                event = EVENT.validate_json(line)
                if terminal is not None:
                    raise UserError("插件在结束后仍发送消息。")
                if isinstance(event, Progress):
                    report(event)
                else:
                    terminal = event
            code = await proc.wait()
    except BaseException as exc:
        await group.stop()
        if isinstance(exc, TimeoutError):
            raise UserError(f"{plugin.label}超时，已停止。请尝试较短的文件。") from None
        raise
    finally:
        group.close()
    if isinstance(terminal, Failure):
        raise UserError(terminal.message)
    if code or not isinstance(terminal, Result):
        raise UserError(f"{plugin.label}进程异常退出。请检查剩余内存、磁盘或运行环境。")
    plugin.check_result(request, root, terminal)
    return terminal
