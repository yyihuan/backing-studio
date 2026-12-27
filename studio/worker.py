"""独立进程只收到本步骤的参数。第三方库的日志不得混入协议或浏览器。"""

import contextlib
import sys
from pathlib import Path

from .core.protocol import Context, Failure, Progress, Registry, Request, Result, UserError


def execute(registry: Registry, root: Path) -> int:
    channel = sys.stdout.buffer

    def send(event: Result | Failure | Progress) -> None:
        channel.write(event.model_dump_json().encode("utf-8") + b"\n")
        channel.flush()

    def progress(fraction: float, message: str) -> None:
        send(Progress(fraction=fraction, message=message))

    try:
        with contextlib.redirect_stdout(sys.stderr):
            req = Request.model_validate_json(sys.stdin.buffer.read(65537))
            plugin = registry[req.plugin]
            plugin.check_input(req)
            params = plugin.options.model_validate(req.params)
            ctx = Context(root.resolve(strict=True), req, progress)
            if not ctx.out.is_dir() or ctx.out.resolve() != ctx.out:
                raise UserError("处理目录异常。")
            result = plugin.handler(ctx, params)
            registry.check_output(ctx, result)
            send(result)
        return 0
    except UserError as error:
        send(Failure(message=str(error)[:360]))
    except OSError:
        send(Failure(message="无法读写工作文件。请检查磁盘空间和文件权限。"))
    except Exception as error:
        send(Failure(message=f"处理组件出现异常（{type(error).__name__}）。请运行环境检查。"))
    return 1
