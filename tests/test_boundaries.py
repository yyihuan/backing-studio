"""结构约束属于测试。无需靠记忆猜测上一个会话希望保留的边界。"""

import ast
import importlib.util
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from studio.catalog import REGISTRY, Submission, prepare
from studio.core.protocol import (
    EVENT,
    Asset,
    Plugin,
    Registry,
    Request,
    Result,
    Strict,
    UserError,
    check_chain,
)
from studio.paths import ROOT


def imports(path):
    location = path.relative_to(ROOT).with_suffix("").parts
    package = ".".join(location[:-1])
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            yield from (n.name for n in node.names)
        elif isinstance(node, ast.ImportFrom):
            prefix = importlib.util.resolve_name("." * node.level + (node.module or ""), package)
            yield from (prefix + "." + n.name for n in node.names)


def test_dependencies_go_in_one_direction():
    for path in (ROOT / "studio").rglob("*.py"):
        parts = path.relative_to(ROOT / "studio").parts
        for name in imports(path):
            dep = name.split(".")
            if parts[0] == "core":
                assert dep[0] not in {"torch", "mlx", "numpy", "aiohttp", "yt_dlp", "scipy"}, path
                assert dep[0] != "studio" or dep[1] == "core", (path, name)
            if parts[0] == "plugins" and dep[0] == "studio":
                assert dep[1] in {"core", "paths", "media", "plugins", "install"}, (path, name)
                if dep[1] == "plugins":
                    assert dep[2] == Path(parts[1]).stem, (path, name)


@pytest.mark.parametrize(
    "bad",
    [
        "",
        "..",
        "a/../b",
        "foo//bar",
        "/home/demo",
        "C:/users/name",
        "d\\a",
        "a.wav:stream",
        ".",
        "trailing. ",
        "CON.wav",
        "sub/NUL",
        "bad?.mp4",
        "file\x00name",
    ],
)
def test_paths(bad):
    with pytest.raises(ValidationError):
        Asset(kind="pcm", file=bad)


def test_plugin_boundaries(tmp_path):
    extra = Plugin("fixture", "合成测试插件", ("master",), ("master",), Strict, lambda *_: None)
    registry = Registry(extra)
    with pytest.raises(ValueError, match="重复插件"):
        registry.add(extra)
    check_chain("master", [extra.bind(), REGISTRY["export"].bind(wav=False)])
    with pytest.raises(ValueError, match="无法处理"):
        check_chain("media", [extra.bind()])
    spec = Request(version=1, plugin="fixture", folder="step", source=None, params={})
    (tmp_path / "step").mkdir()
    (tmp_path / "other").write_bytes(b"test")
    with pytest.raises(UserError, match="目录以外"):
        extra.check_result(
            spec, tmp_path, Result(version=1, files=[Asset(kind="master", file="other")])
        )
    with pytest.raises(UserError, match="文件类型"):
        extra.check_result(
            spec, tmp_path, Result(version=1, files=[Asset(kind="wav", file="other")])
        )
    (tmp_path / "step/x").touch()
    with pytest.raises(ValueError):
        Asset(kind="master", file="step/x").locate(tmp_path)
    try:
        (tmp_path / "step/link").symlink_to(tmp_path / "other")
    except OSError:
        return
    with pytest.raises(ValueError):
        Asset(kind="master", file="step/link").locate(tmp_path)


def test_protocol():
    wire = dict(
        version=1, plugin="decode", folder="stage", source={"kind": "media", "file": "a"}, params={}
    )
    assert Request.model_validate_json(json.dumps(wire)).model_dump(exclude_defaults=True) == wire
    for extra in [{"version": 2}, {"cmd": "other"}, {"folder": "../../x"}]:
        with pytest.raises(ValidationError):
            Request.model_validate({**wire, **extra})
    for data in [
        {"event": "progress", "fraction": 1.01, "message": "x"},
        {"event": "result", "files": []},
        {"event": "result", "files": [{"kind": "master", "file": "a.wav"}]},
        {"event": "end"},
    ]:
        with pytest.raises(ValidationError):
            EVENT.validate_python(data)


@pytest.mark.parametrize("invalid", [-13, 13, 0.2, True, "3", None])
def test_not_a_step(invalid):
    with pytest.raises(ValidationError):
        Submission(semitones=invalid)


def test_zero_is_a_real_bypass():
    assert [s.plugin.key for s in prepare(Submission(), True).steps] == [
        "decode",
        "roformer",
        "export",
    ]
    assert [s.plugin.key for s in prepare(Submission(separate=False), True).steps] == [
        "decode",
        "export",
    ]
    with pytest.raises(UserError):
        prepare(Submission(url="https://youtu.be/aaaaaaaaaaa"), False)
    with pytest.raises(UserError):
        prepare(Submission(profiles=["arbitrary-key"]), True)
    with pytest.raises(ValidationError):
        Submission.model_validate({"separate": "false"})


def test_contract_snapshots_are_current():
    from scripts.contracts import DIRECTORY, snapshots

    for name, expected in snapshots().items():
        assert (DIRECTORY / name).read_text("utf-8") == expected, (
            "如有意修改契约，检查兼容性并运行 python -m scripts.contracts"
        )


def test_generated_wire_schema_requires_event_labels_and_nonzero_pitch():
    from scripts.contracts import snapshots

    schemas = snapshots()
    events = json.loads(schemas["event.v1.json"])
    for ref in events["discriminator"]["mapping"].values():
        assert "event" in events["$defs"][ref.split("/")[-1]]["required"]
    with pytest.raises(ValidationError):
        EVENT.validate_python({"fraction": 0, "message": "missing label"})
    params = json.loads(schemas["plugins.json"])["pitch"]["params"]
    lower, upper = params["properties"]["semitones"]["anyOf"]
    assert lower["minimum"] == -12 and lower["exclusiveMaximum"] == 0
    assert upper["exclusiveMinimum"] == 0 and upper["maximum"] == 12
    assert Submission(semitones=0).semitones == 0
