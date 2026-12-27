"""从当前登记的插件派生安装、环境检查和界面文案。"""

import json
import sys

from .catalog import ROLES, SOURCES
from .core.protocol import UserError


def active():
    return {**ROLES, **{p.PLUGIN.key: p.PLUGIN for p in SOURCES}}


def capabilities() -> dict:
    errors, engines = {}, {}
    for key, plugin in active().items():
        try:
            if plugin.probe:
                engines[key] = plugin.probe()
        except UserError as error:
            errors[key] = str(error)
    return {"errors": errors, "engines": engines}


def prepare():
    for plugin in active().values():
        if plugin.provision:
            try:
                plugin.provision()
            except Exception as error:
                print(f"{plugin.label}组件未能准备好（{type(error).__name__}），可先使用其他功能。")


def doctor() -> int:
    result = capabilities()
    print(json.dumps({"python": sys.version.split()[0], **result}, ensure_ascii=False, indent=2))
    return int(bool(result["errors"]))
