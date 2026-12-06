"""HTTP API for the Home Assistant integration and the Ingress page.

Two servers share these handlers:

* the integration API, bound to 127.0.0.1 by default (the add-on and HA Core
  both use the host network, so nothing else on the LAN can reach it);
* the Ingress server, which also serves the status page and only answers the
  Supervisor's Ingress proxy (Home Assistant handles the user's login).
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from aiohttp import web

from . import __version__
from .controller import Controller, InvalidRequest
from .tv import TvAuthError, TvError
from .updater import UpdateError, Updater

_LOG = logging.getLogger(__name__)

CONTROLLER: web.AppKey[Controller] = web.AppKey("controller", Controller)
UPDATER: web.AppKey[Updater] = web.AppKey("updater", Updater)
PUBLIC_KEY: web.AppKey[str] = web.AppKey("public_key", str)
SETTINGS: web.AppKey[dict[str, Any]] = web.AppKey("settings", dict)
TASKS: web.AppKey[set[asyncio.Task[None]]] = web.AppKey("tasks", set)

INDEX_HTML = Path(__file__).parent / "web" / "index.html"
# The Supervisor's Ingress proxy; loopback for local debugging.
INGRESS_PEERS = frozenset({"172.30.32.2", "127.0.0.1"})


def _error(status: int, message: str) -> web.Response:
    return web.json_response({"error": message}, status=status)


async def _body(request: web.Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except ValueError as err:
        raise web.HTTPBadRequest(text='{"error": "invalid JSON"}') from err
    if not isinstance(body, dict):
        raise web.HTTPBadRequest(text='{"error": "expected a JSON object"}')
    return body


async def get_status(request: web.Request) -> web.Response:
    data = request.app[CONTROLLER].status_dict()
    data["tailscale"].update(request.app[UPDATER].status.to_dict())
    return web.json_response({"version": __version__, **data})


async def get_settings(request: web.Request) -> web.Response:
    return web.json_response(request.app[SETTINGS])


async def get_exit_nodes(request: web.Request) -> web.Response:
    return web.json_response({"exit_nodes": request.app[CONTROLLER].exit_nodes()})


async def post_enable(request: web.Request) -> web.Response:
    await request.app[CONTROLLER].set_enabled(True)
    return web.json_response({"ok": True})


async def post_disable(request: web.Request) -> web.Response:
    await request.app[CONTROLLER].set_enabled(False)
    return web.json_response({"ok": True})


async def put_selection(request: web.Request) -> web.Response:
    mode = (await _body(request)).get("mode")
    if not isinstance(mode, str) or not mode:
        return _error(400, "'mode' must be 'auto' or a node id")
    try:
        await request.app[CONTROLLER].set_mode(mode)
    except InvalidRequest as err:
        return _error(400, str(err))
    return web.json_response({"ok": True})


async def put_candidates(request: web.Request) -> web.Response:
    candidates = (await _body(request)).get("candidates")
    if not isinstance(candidates, list) or not all(isinstance(c, str) for c in candidates):
        return _error(400, "'candidates' must be a list of node ids")
    await request.app[CONTROLLER].set_candidates(candidates)
    return web.json_response({"ok": True})


async def get_public_key(request: web.Request) -> web.Response:
    return web.json_response({"public_key": request.app[PUBLIC_KEY]})


async def post_install_key(request: web.Request) -> web.Response:
    password = (await _body(request)).get("password")
    if not isinstance(password, str) or not password:
        return _error(400, "'password' is required")
    try:
        await request.app[CONTROLLER].install_tv_key(password, request.app[PUBLIC_KEY])
    except TvAuthError as err:
        return _error(401, str(err))
    except TvError as err:
        return _error(502, str(err))
    return web.json_response({"ok": True})


async def post_tailscale_update(request: web.Request) -> web.Response:
    updater = request.app[UPDATER]
    if updater.status.in_progress:
        return _error(409, "an update is already running")

    async def run() -> None:
        try:
            changed = await updater.install()
            _LOG.info("Manual tailscale update: %s", "installed" if changed else "already current")
        except UpdateError as err:
            _LOG.warning("Manual tailscale update failed: %s", err)
        except Exception:
            _LOG.exception("Manual tailscale update failed")

    task = asyncio.create_task(run())
    request.app[TASKS].add(task)
    task.add_done_callback(request.app[TASKS].discard)
    return web.json_response({"ok": True}, status=202)


async def post_tailscale_check(request: web.Request) -> web.Response:
    try:
        latest = await request.app[UPDATER].check()
    except Exception as err:
        return _error(502, f"update check failed: {err}")
    return web.json_response({"latest_version": latest})


async def put_auto_update(request: web.Request) -> web.Response:
    enabled = (await _body(request)).get("enabled")
    if not isinstance(enabled, bool):
        return _error(400, "'enabled' must be true or false")
    await request.app[CONTROLLER].set_auto_update(enabled)
    return web.json_response({"ok": True})


async def get_index(request: web.Request) -> web.FileResponse:
    return web.FileResponse(INDEX_HTML, headers={"Cache-Control": "no-store"})


Handler = Callable[[web.Request], Awaitable[web.StreamResponse]]


@web.middleware
async def ingress_only(request: web.Request, handler: Handler) -> web.StreamResponse:
    if request.remote not in INGRESS_PEERS:
        raise web.HTTPForbidden(text="Use the add-on page in Home Assistant.")
    return await handler(request)


def create_app(
    controller: Controller,
    updater: Updater,
    public_key: str,
    settings: dict[str, Any],
    ingress: bool = False,
) -> web.Application:
    app = web.Application(middlewares=[ingress_only] if ingress else [])
    app[CONTROLLER] = controller
    app[UPDATER] = updater
    app[PUBLIC_KEY] = public_key
    app[SETTINGS] = settings
    app[TASKS] = set()
    if ingress:
        app.router.add_get("/", get_index)
    app.router.add_get("/api/status", get_status)
    app.router.add_get("/api/exit-nodes", get_exit_nodes)
    app.router.add_post("/api/enable", post_enable)
    app.router.add_post("/api/disable", post_disable)
    app.router.add_put("/api/selection", put_selection)
    app.router.add_put("/api/candidates", put_candidates)
    app.router.add_get("/api/ssh-public-key", get_public_key)
    app.router.add_post("/api/tv/install-key", post_install_key)
    app.router.add_get("/api/settings", get_settings)
    app.router.add_post("/api/tailscale/update", post_tailscale_update)
    app.router.add_post("/api/tailscale/check", post_tailscale_check)
    app.router.add_put("/api/tailscale/auto-update", put_auto_update)
    return app
