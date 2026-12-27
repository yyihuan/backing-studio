import argparse
from pathlib import Path


def main() -> int:
    parser = argparse.ArgumentParser(description="伴奏工坊 · 本机制作与试听")
    parser.add_argument("--worker", type=Path, help=argparse.SUPPRESS)
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--no-open", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--install-model", action="store_true", help="安装或校验分离模型")
    parser.add_argument("--doctor", action="store_true", help="检查本机运行环境")
    parser.add_argument("--prepare", action="store_true", help="校验模型，按需准备本平台工具")
    args = parser.parse_args()
    if args.prepare:
        from .diagnostics import prepare

        prepare()
        return 0
    if args.worker:
        from .catalog import REGISTRY
        from .worker import execute

        return execute(REGISTRY, args.worker)
    if args.install_model:
        from .catalog import ROLES

        if ROLES["separate"].provision:
            ROLES["separate"].provision()
        print("当前分离插件已就绪。")
        return 0
    if args.doctor:
        from .diagnostics import doctor

        return doctor()
    import os
    from contextlib import nullcontext

    from .paths import DATA
    from .runtime import runtime_lock
    from .server import serve

    guard = (
        runtime_lock(DATA, installing=False) if "STUDIO_DATA_DIR" in os.environ else nullcontext()
    )
    with guard:
        serve(args.port, not args.no_open)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
