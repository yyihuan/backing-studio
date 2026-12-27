"""macOS 菜单栏应用和安装工具共用的运行锁。进程结束时系统自动释放。"""

import os
import sys
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def runtime_lock(directory: Path, *, installing: bool):
    if sys.platform != "darwin":
        yield
        return
    import fcntl

    directory.mkdir(parents=True, exist_ok=True)
    fd = os.open(directory / ".runtime.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if installing else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            if installing:
                raise SystemExit(
                    "伴奏工坊正在运行或安装中。请下载成品，退出应用后再安装。"
                ) from None
            raise SystemExit("伴奏工坊正在安装，请稍后重新启动。") from None
        yield
    finally:
        os.close(fd)
