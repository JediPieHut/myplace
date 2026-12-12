"""Local-only FastAPI core and static shell."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
import re

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

from .registry import COMMUNITY_KINDS, DATA_LIMIT, MANIFEST_LIMIT, decode_object, disk_catalog, valid_id, validate_manifest
from .store import (
    Store, has_supported_data, imported, installed, listing, read_data, replace_data,
    save_import, save_installation, tab_entry,
)

HOST = re.compile(r"(localhost|127\.0\.0\.1|\[::1\])(?::([1-9][0-9]{0,4}))?", re.IGNORECASE | re.ASCII)
CSP = ("default-src 'none'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
       "img-src 'self' data:; font-src 'self'; connect-src 'self'; "
       "frame-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")


def asset_root():
    package = Path(__file__).resolve().parent
    bundled = package / "assets"
    return bundled if bundled.is_dir() else package.parent


def default_state_dir():
    return Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share") / "myplace"


def origin_from(host, scheme):
    match = HOST.fullmatch(host)
    if not match or scheme not in {"http", "https"}:
        return None
    hostname, port = match.groups()
    if port and int(port) > 65535:
        return None
    default_port = "80" if scheme == "http" else "443"
    return f"{scheme}://{hostname.lower()}" + (f":{port}" if port and port != default_port else "")


async def read_json(request: Request, limit: int, *, preserve_text=False):
    content_type = request.headers.get("content-type", "").split(";", 1)[0].strip().lower()
    if content_type != "application/json":
        raise HTTPException(415, "Content-Type must be application/json")
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > limit:
            raise HTTPException(413, "JSON payload is too large")
        payload.extend(chunk)
    try:
        value = decode_object(payload)
        return payload.decode("utf-8") if preserve_text else value
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


def check_id(key):
    if not valid_id(key):
        raise HTTPException(404, "Unknown tab")


def create_app(plugin_dir=None, static_dir=None, state_dir=None):
    assets = asset_root()
    plugins = Path(plugin_dir or os.environ.get("MYPLACE_PLUGIN_DIR") or assets / "plugins").expanduser().absolute()
    static = Path(static_dir or assets / "static").expanduser().resolve()
    store = Store(Path(state_dir or os.environ.get("MYPLACE_DATA_DIR") or default_state_dir()).expanduser().absolute())

    @asynccontextmanager
    async def lifespan(_app):
        await run_in_threadpool(store.prepare)
        yield

    app = FastAPI(title="MyPlace", docs_url=None, redoc_url=None, openapi_url=None,
                  redirect_slashes=False, lifespan=lifespan)

    @app.middleware("http")
    async def protect(request: Request, call_next):
        hosts = request.headers.getlist("host")
        expected = origin_from(hosts[0], request.scope["scheme"]) if len(hosts) == 1 else None
        origins = request.headers.getlist("origin")
        write = request.method not in {"GET", "HEAD", "OPTIONS"}
        if not expected:
            response = JSONResponse({"detail": "Host must be localhost or a loopback address"}, status_code=400)
        elif ((origins or write) and origins != [expected]) or (write and request.headers.get("sec-fetch-site") == "cross-site"):
            response = JSONResponse({"detail": "Same-origin request required"}, status_code=403)
        else:
            response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers.setdefault("X-Frame-Options", "DENY")
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/")
    def shell():
        index = static / "index.html"
        if not index.is_file() or index.is_symlink():
            raise HTTPException(503, "Static dashboard shell is missing")
        return FileResponse(index, media_type="text/html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/tabs")
    def tabs():
        catalog = disk_catalog(plugins)
        with store.session() as db:
            return {"tabs": listing(db, catalog)}

    @app.get("/api/setup")
    def get_setup():
        return store.setup_state()

    @app.put("/api/setup")
    async def put_setup(request: Request):
        body = await read_json(request, MANIFEST_LIMIT)
        if (body.keys() - {'completed', 'hermes_opt_in'} or body.get('completed') is not True
                or type(body.get('hermes_opt_in', False)) is not bool):
            raise HTTPException(422, 'Expected completed: true and optional hermes_opt_in boolean')
        await run_in_threadpool(store.complete_setup, body.get('hermes_opt_in'))
        return await run_in_threadpool(store.setup_state)

    @app.get("/api/tabs/{key}/manifest")
    def download_manifest(key: str):
        check_id(key)
        catalog = disk_catalog(plugins)
        with store.session() as db:
            manifest, _ = installed(db, key)
            manifest = manifest or imported(db, key) or catalog.get(key)
            if manifest is None or manifest["kind"] not in COMMUNITY_KINDS:
                raise HTTPException(404, "No shareable manifest for this tab")
        return JSONResponse(manifest, headers={"Content-Disposition": f'attachment; filename="{key}.json"'})

    @app.post("/api/import", status_code=201)
    async def import_manifest(request: Request):
        body = await read_json(request, MANIFEST_LIMIT)
        try:
            manifest = validate_manifest(body, community=True)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        return await run_in_threadpool(import_tab, manifest)

    def import_tab(manifest):
        key = manifest["id"]
        catalog = disk_catalog(plugins)
        with store.session(write=True) as db:
            if key in catalog or imported(db, key) or installed(db, key)[0] or has_supported_data(db, key):
                raise HTTPException(409, "Plugin ID already exists")
            save_import(db, manifest)
        return tab_entry(manifest)

    @app.post("/api/tabs/{key}/{action}")
    def tab_action(key: str, action: str):
        check_id(key)
        if action not in {"install", "enable", "disable", "uninstall"}:
            raise HTTPException(404, "Unknown tab action")
        catalog = disk_catalog(plugins)
        with store.session(write=True) as db:
            available = imported(db, key) or catalog.get(key)
            manifest, enabled = installed(db, key)
            if not (available or manifest):
                raise HTTPException(404, "Unknown tab")
            if action == "install" and manifest is None:
                manifest = available
                save_installation(db, manifest)
            elif action == "enable":
                if manifest is None:
                    raise HTTPException(409, "Install this tab before enabling it")
                db.execute("UPDATE installed SET enabled = 1 WHERE id = ?", (key,))
                enabled = True
            elif action == "disable" and manifest is not None:
                db.execute("UPDATE installed SET enabled = 0 WHERE id = ?", (key,))
                enabled = False
            elif action == "uninstall" and manifest is not None:
                if key == 'agents':
                    db.execute('UPDATE setup SET hermes_opt_in = 0 WHERE id = 1')
                db.execute("DELETE FROM installed WHERE id = ?", (key,))
                return tab_entry(available or manifest)
            return tab_entry(available, manifest, enabled)

    def tab_data(key, value=None, if_match=()):
        check_id(key)
        catalog = disk_catalog(plugins)
        with store.session(write=value is not None) as db:
            manifest, enabled = installed(db, key)
            if not manifest and key not in catalog and not imported(db, key):
                raise HTTPException(404, "Unknown tab")
            if not enabled:
                raise HTTPException(409, "Install and enable this tab to access its data")
            kind = manifest["kind"]
            current, etag = read_data(db, key, kind)
            if value is not None:
                # The write transaction locks out other writers before reading the revision.
                if not if_match:
                    raise HTTPException(428, "If-Match is required")
                if len(if_match) != 1 or if_match[0].strip(" \t") != etag:
                    raise HTTPException(412, "Tab data changed; fetch it again before saving")
                etag = replace_data(db, key, kind, value)
                current = value
        return Response(current, media_type="application/json", headers={"ETag": etag})

    @app.get("/api/data/{key}")
    def get_data(key: str):
        return tab_data(key)

    @app.put("/api/data/{key}")
    async def put_data(key: str, request: Request):
        check_id(key)
        # A PUT validator must identify the representation saved without transformation.
        value = await read_json(request, DATA_LIMIT, preserve_text=True)
        return await run_in_threadpool(tab_data, key, value, request.headers.getlist("if-match"))

    from .extensions import extension_router
    from .telemetry import create_router as telemetry_router
    from . import gaming, library, life, media, tools, watches
    for module in (gaming, library, life, media, tools, watches):
        app.include_router(module.create_router(store, plugins))
    app.include_router(telemetry_router(store, plugins))
    app.include_router(extension_router(assets, static, store.path))

    app.mount("/static", StaticFiles(directory=static, check_dir=False), name="static")
    return app


app = create_app()