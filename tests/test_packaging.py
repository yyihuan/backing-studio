"""打包只应包含源文件。升级期间服务和安装器不能同时改动程序。"""

import hashlib
import sys
from dataclasses import replace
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
    app = replace(install_macos.variant(), state=state)
    calls = []
    monkeypatch.setattr(install_macos, "_replace", lambda item: calls.append(item))
    with runtime_lock(state, installing=False):
        with runtime_lock(state, installing=False), pytest.raises(SystemExit, match="退出"):
            install_macos.install(app)
        assert calls == []
    with runtime_lock(state, installing=True):
        with pytest.raises(SystemExit, match="重新启动"), runtime_lock(state, installing=False):
            pytest.fail("安装期间不应启动")
        assert calls == []
    install_macos.install(app)
    assert calls == [app]


def test_side_by_side_has_separate_runtime_and_identity():
    primary, other = install_macos.variant(), install_macos.variant(True)
    assert primary.name == "伴奏工坊.app" and primary.state.name == "BackingStudio"
    assert other.name != primary.name and other.identifier != primary.identifier
    assert primary.state != other.state and install_macos.VERSION in other.name
