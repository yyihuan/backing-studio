"""打包只应包含源文件。升级期间服务和安装器不能同时改动程序。"""

import hashlib
import sys
from zipfile import ZipFile

import pytest

from scripts import bundle, install_macos
from studio.runtime import runtime_lock


def test_source_bundle_is_reproducible_and_excludes_runtime(tmp_path):
    first = bundle.bundle(tmp_path / "first")
    second = bundle.bundle(tmp_path / "second")
    assert first.read_bytes() == second.read_bytes()
    digest = first.with_suffix(".zip.sha256").read_text("utf-8").split()[0]
    assert digest == hashlib.sha256(first.read_bytes()).hexdigest()
    with ZipFile(first) as archive:
        assert not archive.testzip()
        names = archive.namelist()
        assert len(names) == len(set(names))
        assert all(
            name.startswith("BackingStudio/")
            and not {"assets", ".scratch", ".venv", "__pycache__", "build", "dist"}.intersection(
                name.split("/")
            )
            for name in names
        )
        assert "BackingStudio/Start-Windows.cmd" in names
        assert "BackingStudio/studio/web/index.html" in names
        assert archive.getinfo("BackingStudio/启动伴奏工坊.command").external_attr >> 16 & 0o111
        assert "BackingStudio/contracts/plugins.json" in names


@pytest.mark.skipif(sys.platform != "darwin", reason="macOS 应用升级锁")
def test_install_requires_service_exit(tmp_path, monkeypatch):
    state = tmp_path / "user data"
    monkeypatch.setattr(install_macos, "STATE", state)
    calls = []
    monkeypatch.setattr(install_macos, "_replace", lambda: calls.append(1))
    with runtime_lock(state, installing=False):
        with runtime_lock(state, installing=False), pytest.raises(SystemExit, match="退出"):
            install_macos.install()
        assert calls == []
    with runtime_lock(state, installing=True):
        with pytest.raises(SystemExit, match="重新启动"), runtime_lock(state, installing=False):
            pytest.fail("安装期间不应启动")
        assert calls == []
    install_macos.install()
    assert calls == [1]
