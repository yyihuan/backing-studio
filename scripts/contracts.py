"""把可执行契约投影为语言无关的 JSON。只改 Python 声明，再运行本模块。"""

import json

from studio.catalog import REGISTRY
from studio.core.protocol import EVENT, Request
from studio.core.source import Inspection
from studio.delivery import Playback
from studio.paths import ROOT

DIRECTORY = ROOT / "contracts"


def snapshots() -> dict[str, str]:
    # 构造事件时 Python 可填默认标签，跨进程解析联合类型时标签必须存在。
    events = EVENT.json_schema()
    tag = events["discriminator"]["propertyName"]
    for ref in events["discriminator"]["mapping"].values():
        required = events["$defs"][ref.split("/")[-1]].setdefault("required", [])
        if tag not in required:
            required.insert(0, tag)
    models = {
        "request.v1.json": Request.model_json_schema(),
        "event.v1.json": events,
        "inspection.v1.json": Inspection.model_json_schema(),
        "playback.v1.json": Playback.model_json_schema(),
        "plugins.json": {
            p.key: {
                "consumes": p.consumes,
                "produces": p.produces,
                "accepts": p.accepts,
                "params": p.options.model_json_schema(),
            }
            for p in REGISTRY.values()
        },
    }
    return {
        name: json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"
        for name, data in models.items()
    }


if __name__ == "__main__":
    DIRECTORY.mkdir(exist_ok=True)
    for name, body in snapshots().items():
        (DIRECTORY / name).write_text(body, encoding="utf-8", newline="\n")
