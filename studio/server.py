"""回环地址应用。用户只能提交音频参数，不能指定本地路径或可执行命令。"""

import asyncio
import json
import secrets
import shutil
import socket
import tempfile
import webbrowser
from pathlib import Path
from urllib.parse import quote, unquote

from aiohttp import web
from pydantic import ValidationError

from .catalog import ReviewedSubmission, Settings, Submission, choices, finish, prepare
from .core.jobs import Job, Jobs
from .core.protocol import Asset, Plan, UserError
from .core.source import SourceRequest
from .diagnostics import active, capabilities
from .media import MAX_BYTES, MAX_SECONDS
from .paths import WEB
from .previews import Previews

PREVIEWS = web.AppKey("previews", Previews)
JOBS = web.AppKey("jobs", Jobs)
TOKEN = web.AppKey("token", str)
CONFIG = web.AppKey("config", dict)
HOST = web.AppKey("host", str)
SCANNED = web.AppKey("scanned", set)
GATE = web.AppKey("upload_gate", asyncio.Lock)


@web.middleware
async def guard(request, handler):
    host = request.app[HOST]
    if (
        request.headers.get("Host") != host
        or request.headers.get("Origin", f"http://{host}") != f"http://{host}"
    ):
        raise web.HTTPForbidden()
    landing = (
        request.method == "GET"
        and request.path == "/"
        and request.headers.get("Sec-Fetch-Mode") == "navigate"
        and request.headers.get("Sec-Fetch-Dest") == "document"
    )
    if not landing and request.headers.get("Sec-Fetch-Site", "none") not in {"none", "same-origin"}:
        raise web.HTTPForbidden()
    if request.path.startswith("/api/") and not secrets.compare_digest(
        request.headers.get("X-Studio", "").encode(), request.app[TOKEN].encode()
    ):
        raise web.HTTPForbidden()
    try:
        response = await handler(request)
    except UserError as exc:
        response = web.json_response({"error": str(exc)}, status=400)
    except (ValidationError, ValueError, UnicodeError, json.JSONDecodeError):
        response = web.json_response({"error": "输入格式无效，请检查文件和设置。"}, status=400)
    except OSError:
        response = web.json_response(
            {"error": "无法访问临时目录，请检查磁盘空间与权限。"}, status=500
        )
    response.headers.update(
        {
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Content-Security-Policy": "default-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:",
        }
    )
    return response


async def index(request):
    html = (WEB / "index.html").read_text(encoding="utf-8")
    return web.Response(
        text=html.replace("__SESSION__", request.app[TOKEN]), content_type="text/html"
    )


async def static(request):
    return web.FileResponse(WEB / request.match_info["asset"])


async def setup(request):
    return web.json_response(
        {**request.app[CONFIG], "max_bytes": MAX_BYTES, "max_minutes": MAX_SECONDS // 60}
    )


async def profiles(request):
    available = await asyncio.to_thread(choices)
    request.app[SCANNED].clear()
    request.app[SCANNED].update(available)
    return web.json_response([{"key": key, "label": label} for key, label in available.items()])


async def list_jobs(request):
    return web.json_response([job.view() for job in reversed(request.app[JOBS].items.values())])


def find_job(request) -> Job:
    job = request.app[JOBS].items.get(request.match_info["id"])
    if not job:
        raise web.HTTPNotFound()
    return job


def require(app: web.Application, plan: Plan) -> None:
    errors = app[CONFIG]["errors"]
    needed = {step.plugin.key for step in plan.steps}
    for name, plugin in active().items():
        if plugin.key in needed and name in errors:
            raise UserError(errors[name])


async def read_options(request, schema):
    if (
        request.content_type != "application/json"
        or request.content_length is None
        or request.content_length > 16384
    ):
        raise UserError("设置格式不正确。")
    return schema.model_validate_json(await request.read())


async def upload_to(request, root: Path) -> Asset:
    size = request.content_length
    if not size or size > MAX_BYTES or request.headers.get("Content-Encoding"):
        raise UserError("请选择非空文件，文件上限为 2 GiB。")
    if shutil.disk_usage(root).free < size + 1024**3:
        raise UserError("可用空间不足。请为音频处理预留至少 1 GB。")
    asset = Asset(kind="media", file="source.bin")
    total = 0
    with (root / asset.file).open("xb") as handle:
        async for block in request.content.iter_chunked(1024**2):
            total += len(block)
            if total > size:
                raise UserError("上传文件超过声明大小。")
            await asyncio.to_thread(handle.write, block)
    if total != size:
        raise UserError("文件传输中断，请重新选择。")
    return asset


def check_profiles(app, keys):
    if len(set(keys)) != len(keys) or not set(keys).issubset(app[SCANNED]):
        raise UserError("请重新查找并选择本机浏览器。")


async def inspect_source(request):
    form = await read_options(request, SourceRequest)
    check_profiles(request.app, form.profiles)
    return web.json_response(await request.app[PREVIEWS].create(form))


async def submit(request):
    app = request.app
    upload = request.content_type == "application/octet-stream"
    if upload:
        form = Submission.model_validate_json(unquote(request.headers.get("X-Settings", "")))
        title = Path(unquote(request.headers.get("X-Name", "本地音频"))).stem
    else:
        form = await read_options(request, ReviewedSubmission)
    async with app[GATE]:
        if not upload:
            check_profiles(app, form.profiles)
            inspection = app[PREVIEWS].review(form)
            form = form.model_copy(update={"url": inspection.canonical_url})
            title = inspection.source.title
        plan = prepare(form, upload)
        require(app, plan)
        jobs = app[JOBS]
        root = jobs.reserve()
        try:
            source = await upload_to(request, root) if upload else None
            job = jobs.submit(root, title, form.semitones, form.separate, plan, source)
            if not upload:
                del app[PREVIEWS].items[form.preview_id]
        except BaseException:
            shutil.rmtree(root, ignore_errors=True)
            raise
    return web.json_response(job.view(), status=202)


async def retune(request):
    options = await read_options(request, Settings)
    parent = find_job(request)
    if not parent.base:
        raise UserError("找不到原调母带。")
    plan = finish([], parent.base.kind, options)
    require(request.app, plan)
    return web.json_response(
        request.app[JOBS].reuse(parent, options.semitones, plan).view(), status=202
    )


async def cancel(request):
    job = find_job(request)
    await request.app[JOBS].cancel(job)
    return web.json_response(job.view())


async def remove(request):
    request.app[JOBS].remove(find_job(request))
    return web.json_response({"deleted": True})


async def media(request):
    job = find_job(request)
    kind = request.match_info["kind"]
    if job.status != "done" or kind not in job.outputs:
        raise web.HTTPNotFound()
    source = job.outputs[kind].locate(job.root)
    disposition = "attachment" if "download" in request.query else "inline"
    return web.FileResponse(
        source,
        headers={
            "Content-Type": "audio/mp4" if kind == "m4a" else "audio/wav",
            "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(job.filename(kind))}",
        },
    )


def create_app(host: str, directory: Path) -> web.Application:
    app = web.Application(middlewares=[guard], client_max_size=16384)
    app[HOST], app[TOKEN], app[JOBS] = host, secrets.token_urlsafe(24), Jobs(directory)
    app[PREVIEWS] = Previews(app[JOBS].directory)
    app[CONFIG], app[SCANNED], app[GATE] = capabilities(), set(), asyncio.Lock()
    app.add_routes(
        [
            web.get("/", index),
            web.get(r"/{asset:app\.js|source\.js|style\.css|mark\.svg|deck\.svg}", static),
            web.get("/api/setup", setup),
            web.post("/api/profiles", profiles),
            web.post("/api/inspect", inspect_source),
            web.get("/api/jobs", list_jobs),
            web.post("/api/jobs", submit),
            web.post("/api/jobs/{id}/retune", retune),
            web.post("/api/jobs/{id}/cancel", cancel),
            web.delete("/api/jobs/{id}", remove),
            web.get("/media/{id}/{kind:m4a|wav}", media),
        ]
    )

    async def close(server):
        await server[PREVIEWS].close()
        await server[JOBS].close()

    app.on_shutdown.append(close)
    return app


def serve(port: int, auto_open: bool) -> None:
    with (
        socket.socket() as sock,
        tempfile.TemporaryDirectory(prefix="backing-studio-", ignore_cleanup_errors=True) as tmp,
    ):
        sock.bind(("127.0.0.1", port))
        host = f"127.0.0.1:{sock.getsockname()[1]}"
        app = create_app(host, Path(tmp))

        def ready(_):
            print(
                f"伴奏工坊  http://{host}/\n关闭此终端或按 Ctrl+C 退出。退出前请下载成品。",
                flush=True,
            )
            if auto_open:
                webbrowser.open(f"http://{host}/")

        web.run_app(
            app,
            sock=sock,
            print=ready,
            access_log=None,
            shutdown_timeout=6,
            handler_cancellation=True,
            keepalive_timeout=15,
        )
