"""独立评审后固定的行为，用替代插件和可控调度点检验。"""

import asyncio
import sys

import pytest

from studio import catalog, diagnostics
from studio.core import jobs, runner
from studio.core.jobs import Job, Jobs
from studio.core.protocol import Asset, Plugin, Request, Result, Strict, UserError
from studio.plugins import decode
from studio.plugins.links import profiles


def test_profile_key_rejects_replaced_folder_or_database(tmp_path, monkeypatch):
    path = tmp_path / "Library/Application Support/Microsoft Edge Dev/Default"
    db = path / "Network/Cookies"
    db.parent.mkdir(parents=True)
    db.touch()
    discover = profiles.discover
    monkeypatch.setattr(profiles, "discover", lambda: discover(tmp_path, "darwin"))
    (first,) = profiles.discover()
    db.rename(db.with_name("old"))
    db.touch()
    with pytest.raises(UserError):
        profiles.selected([first.key])
    (second,) = profiles.discover()
    path.rename(path.with_name("archive"))
    db.parent.mkdir(parents=True)
    db.touch()
    with pytest.raises(UserError):
        profiles.selected([second.key])


@pytest.mark.parametrize("component", ["Microsoft Edge Dev", "Default", "Network", "Cookies"])
def test_discovery_rejects_directory_redirection(tmp_path, component):
    path = tmp_path / "Library/Application Support/Microsoft Edge Dev/Default/Network/Cookies"
    path.parent.mkdir(parents=True)
    path.touch()
    where = next(p for p in [path, *path.parents] if p.name == component)
    elsewhere = tmp_path / "other"
    folder = where.is_dir()
    where.rename(elsewhere)
    try:
        where.symlink_to(elsewhere, target_is_directory=folder)
    except OSError:
        pytest.skip("This account cannot create symlinks.")
    assert profiles.discover(tmp_path, "darwin") == []


async def test_client_disconnect_does_not_interrupt_cleanup(tmp_path, monkeypatch):
    started, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    original = runner.ProcessGroup.stop
    processes = []

    async def pause(self):
        cleaning.set()
        try:
            await release.wait()
        finally:
            await original(self)
            processes.append(self.process.returncode)

    monkeypatch.setattr(runner.ProcessGroup, "stop", pause)
    prog = 'import sys,time;sys.stdin.read();print(\'{"event":"progress","fraction":0.1,"message":"test"}\',flush=True);time.sleep(30)'
    monkeypatch.setattr(runner, "self_command", lambda: [sys.executable, "-c", prog])
    monkeypatch.setattr(Job, "progress", lambda *args: started.set())
    service = Jobs(tmp_path)
    job = service.submit(
        service.reserve(),
        "check",
        0,
        False,
        catalog.prepare(catalog.Submission(separate=False), True),
        Asset(kind="media", file="in"),
    )
    await asyncio.wait_for(started.wait(), 5)
    request = asyncio.create_task(service.cancel(job))
    await asyncio.wait_for(cleaning.wait(), 5)
    request.cancel()
    await asyncio.gather(request, return_exceptions=True)
    release.set()
    await asyncio.gather(service.cancel(job), service.close())
    assert job.status == "cancelled" and not job.root.exists()
    assert len(processes) == 1 and processes[0] is not None


async def test_cancel_mid_spawn(tmp_path, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()
    original = asyncio.create_subprocess_exec
    spawned = []

    async def create(*args, **kwargs):
        proc = await original(sys.executable, "-c", "import sys;sys.stdin.read()", **kwargs)
        spawned.append(proc)
        started.set()
        await release.wait()
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", create)
    spec = Request(version=1, folder="step", plugin="decode", source=None, params={})
    task = asyncio.create_task(runner.run_step(decode.PLUGIN, spec, tmp_path, lambda x: None))
    await asyncio.wait_for(started.wait(), 5)
    task.cancel()
    release.set()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert spawned[0].returncode is not None


@pytest.mark.parametrize("fail", [True, False])
async def test_inplace_plugin_cannot_change_base_in_any_generation(tmp_path, monkeypatch, fail):
    from dataclasses import replace

    store = Jobs(tmp_path)
    parent = Job(
        store.reserve(),
        "test",
        0,
        True,
        ["test"],
        status="done",
        base=Asset(kind="master", file="x.wav"),
    )
    path = parent.root / "x.wav"
    path.write_bytes(b"keep me")

    async def clobber(plugin, request, root, progress):
        work = request.source.locate(root)
        assert work.read_bytes() == b"keep me"
        work.write_bytes(b"overwritten")
        if fail:
            raise UserError("停止")
        (root / "export.m4a").write_bytes(b"test")
        return Result(version=1, files=[Asset(kind="m4a", file="export.m4a")])

    monkeypatch.setattr(jobs, "run_step", clobber)
    for _ in range(2):
        plan = replace(catalog.finish([], "master", catalog.Settings()), approve=lambda *_: {})
        child = store.reuse(parent, 0, plan)
        await child.task
        assert child.status == ("failed" if fail else "done")
        if fail:
            assert child.detail == "停止"
        assert path.read_bytes() == b"keep me"
        assert child.base.locate(child.root).read_bytes() == b"keep me"
        assert not (child.root / "working.wav").exists()
        parent = child


def test_active_algorithm_owns_probe_and_provision(monkeypatch):
    touched = []
    alt = Plugin(
        "custom",
        "无需权重",
        ("pcm",),
        ("master",),
        Strict,
        lambda *_: None,
        probe=lambda: "离线测试",
        provision=lambda: touched.append(1),
    )
    monkeypatch.setitem(catalog.ROLES, "separate", alt)
    monkeypatch.setattr(diagnostics, "SOURCES", ())
    monkeypatch.delitem(catalog.ROLES, "pitch", raising=False)
    diagnostics.prepare()
    assert touched == [1]
    assert diagnostics.capabilities()["engines"]["separate"] == "离线测试"
    assert [s.plugin.key for s in catalog.prepare(catalog.Submission(), True).steps] == [
        "decode",
        "custom",
        "export",
    ]


@pytest.mark.parametrize("problem", ["bad-m4a", "bad-wav", "missing-wav", "missing-metadata"])
async def test_publication_rejects_malformed_export(tmp_path, problem, monkeypatch, tone):
    store = Jobs(tmp_path)
    root = store.reserve()
    (root / "tone.wav").write_bytes(tone)
    real = jobs.run_step

    async def broken(*args):
        result = await real(*args)
        if problem == "missing-wav":
            return Result(version=1, files=result.files[:1], metrics=result.metrics)
        if problem == "missing-metadata":
            return Result(version=1, files=result.files)
        result.files[int(problem == "bad-wav")].locate(root).write_bytes(b"broken")
        return result

    monkeypatch.setattr(jobs, "run_step", broken)
    plan = catalog.finish([], "pcm", catalog.Settings(wav=True))
    job = store.submit(root, "track", 0, False, plan, Asset(kind="pcm", file="tone.wav"))
    await job.task
    assert job.status == "failed" and not job.view()["files"]
    assert job.view()["can_reuse"]


async def test_new_version_only_inherits_source_warnings(tmp_path, tone):
    store = Jobs(tmp_path)
    root = store.reserve()
    (root / "original.wav").write_bytes(tone)
    parent = Job(
        root,
        "录音",
        5,
        True,
        ["test"],
        status="done",
        base=Asset(kind="pcm", file="original.wav"),
        notes=["原音源提示", "仅旧版移调的提示"],
        base_notes=("原音源提示",),
    )
    for _ in range(2):
        job = store.reuse(parent, 0, catalog.finish([], "pcm", catalog.Settings()))
        await job.task
        assert job.status == "done" and job.notes == ["原音源提示"]
        parent = job


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX 工具可自行处理 SIGTERM")
async def test_grace_before_killing_and_separate_temp(tmp_path, monkeypatch):
    """模拟一个在退出回调中释放本机资源的外部引擎。"""
    code = """
from pathlib import Path
import signal,sys,time,tempfile
sys.stdin.read()
def finish(*args):
    time.sleep(.09)
    (Path(tempfile.gettempdir())/"released").write_text("released")
    sys.exit(0)
signal.signal(signal.SIGTERM,finish)
print('{"event":"progress","fraction":0.5,"message":"ready"}',flush=True)
time.sleep(12)
"""
    monkeypatch.setattr(runner, "self_command", lambda: [sys.executable, "-c", code])
    ready = asyncio.Event()
    request = Request(version=1, plugin="decode", folder="step", source=None, params={})
    task = asyncio.create_task(
        runner.run_step(decode.PLUGIN, request, tmp_path, lambda _: ready.set())
    )
    await asyncio.wait_for(ready.wait(), timeout=5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert (tmp_path / "step" / "released").read_text() == "released"
