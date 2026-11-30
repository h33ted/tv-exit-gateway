"""Local HTTP API consumed by the Home Assistant integration.

Bound to 127.0.0.1 by default: the add-on and HA Core both use the host network,
so nothing else on the LAN can reach it.
"""

from __future__ import annotations

from typing import Any

from aiohttp import web

from . import __version__
from .controller import Controller, InvalidRequest
from .tv import TvAuthError, TvError

CONTROLLER: web.AppKey[Controller] = web.AppKey("controller", Controller)
PUBLIC_KEY: web.AppKey[str] = web.AppKey("public_key", str)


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
    return web.json_response({"version": __version__, **request.app[CONTROLLER].status_dict()})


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


def create_app(controller: Controller, public_key: str) -> web.Application:
    app = web.Application()
    app[CONTROLLER] = controller
    app[PUBLIC_KEY] = public_key
    app.router.add_get("/api/status", get_status)
    app.router.add_get("/api/exit-nodes", get_exit_nodes)
    app.router.add_post("/api/enable", post_enable)
    app.router.add_post("/api/disable", post_disable)
    app.router.add_put("/api/selection", put_selection)
    app.router.add_put("/api/candidates", put_candidates)
    app.router.add_get("/api/ssh-public-key", get_public_key)
    app.router.add_post("/api/tv/install-key", post_install_key)
    return app
