"""工作进程及其所有子进程共用一次生存期。Windows 在传出任务前先绑定 Job Object。"""

import asyncio
import os
import signal
from contextlib import suppress

from .protocol import UserError


class ProcessGroup:
    def __init__(self, process: asyncio.subprocess.Process):
        self.process = process
        self.handle = None

    def bind(self):
        if os.name != "nt":
            return
        import win32api
        import win32con
        import win32job

        try:
            self.handle = win32job.CreateJobObject(None, None)
            kind = win32job.JobObjectExtendedLimitInformation
            limits = win32job.QueryInformationJobObject(self.handle, kind)
            limits["BasicLimitInformation"]["LimitFlags"] |= (
                win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
            )
            win32job.SetInformationJobObject(self.handle, kind, limits)
            worker = win32api.OpenProcess(
                win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, self.process.pid
            )
            try:
                win32job.AssignProcessToJobObject(self.handle, worker)
            finally:
                worker.Close()
        except win32api.error:
            raise UserError("不能建立独立的 Windows 任务进程组，处理尚未开始。") from None

    def close(self):
        if self.handle is not None:
            self.handle.Close()
            self.handle = None

    async def stop(self):
        self.close()
        if os.name == "nt":
            with suppress(ProcessLookupError):
                if self.process.returncode is None:
                    self.process.kill()
            await self.process.communicate()
            return
        # 先允许处理器释放文件和其自行管理的进程，再收掉未退出的进程组。
        with suppress(ProcessLookupError):
            os.killpg(self.process.pid, signal.SIGTERM)
        settled = asyncio.create_task(self.process.communicate())
        try:
            await asyncio.wait_for(asyncio.shield(settled), 3)
        except TimeoutError:
            pass
        finally:
            with suppress(ProcessLookupError):
                os.killpg(self.process.pid, signal.SIGKILL)
        await settled
