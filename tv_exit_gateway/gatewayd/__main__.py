"""Add-on entry point: wire everything up, run until SIGTERM, clean up."""

from __future__ import annotations

import asyncio
import contextlib
import ipaddress
import logging
import signal
import sys

from aiohttp import web

from . import __version__
from .api import create_app
from .config import ConfigError, load
from .controller import Controller
from .netns import Namespace
from .probe import Prober
from .procs import ManagedProcess, dnsmasq_argv
from .runner import SubprocessRunner
from .state import StateStore
from .tailscale import Tailscale
from .tv import TvController, ensure_keypair
from .updater import AiohttpHttp, Updater

INGRESS_PORT = 8099  # Supervisor default ingress_port (not set in config.yaml)
UPDATE_INTERVAL = 24 * 3600

_LOG = logging.getLogger("gatewayd")


async def main() -> int:
    try:
        cfg = load()
    except ConfigError as err:
        logging.basicConfig(level=logging.INFO)
        _LOG.error("Invalid configuration: %s", err)
        return 1

    logging.basicConfig(
        level=cfg.log_level.upper(),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    _LOG.info("TV Exit Gateway %s starting", __version__)

    runner = SubprocessRunner()
    ns = Namespace(runner)
    host_gw, host_dev = await ns.detect_default_route()
    parent = cfg.parent_interface or host_dev
    router = str(cfg.lan_gateway) if cfg.lan_gateway else host_gw
    if ipaddress.IPv4Address(router) not in cfg.gateway_iface.network:
        _LOG.error("Router %s is not inside %s; set lan_gateway", router, cfg.gateway_iface)
        return 1

    public_key = ensure_keypair(cfg.data_dir / "ssh")
    _LOG.info("Gateway SSH public key (add to the TV's ~/.ssh/authorized_keys):\n%s", public_key)

    await ns.setup(parent, cfg.gateway_iface, router)

    ts = Tailscale(
        runner, ns, cfg.data_dir / "tailscale", cfg.tailscale_hostname, cfg.tailscale_auth_key
    )
    (cfg.data_dir / "tailscale").mkdir(parents=True, exist_ok=True)
    dns = ManagedProcess("dnsmasq", dnsmasq_argv(ns.exec_args(), cfg.gateway_ip, cfg.dns_upstreams))
    daemon = ManagedProcess("tailscaled", ())

    tv = TvController(cfg.tv_host, cfg.tv_ssh_port, cfg.tv_ssh_user, cfg.data_dir / "ssh")
    controller = Controller(
        tailscale=ts,
        tv=tv,
        prober=Prober(runner, ns),
        store=StateStore(cfg.data_dir / "state.json"),
        gateway_ip=cfg.gateway_ip,
        router_ip=router,
        probe_interval=cfg.probe_interval,
    )

    # Pick the newest tailscale (bundled or previously downloaded) before starting it.
    updater = Updater(
        ts,
        daemon,
        controller.lock,
        AiohttpHttp(),
        store=cfg.data_dir / "tailscale-bin",
        bundled=ts.bin_dir,
    )
    await updater.prepare()
    daemon.set_argv(ts.daemon_argv())
    dns.start()
    daemon.start()

    settings = {
        "gateway_ip": str(cfg.gateway_iface),
        "router": router,
        "parent_interface": parent,
        "tv_host": cfg.tv_host,
        "tv_ssh_user": cfg.tv_ssh_user,
        "tailscale_hostname": cfg.tailscale_hostname,
        "dns_upstreams": list(cfg.dns_upstreams),
        "reconcile_interval": cfg.reconcile_interval,
        "probe_interval": cfg.probe_interval,
    }
    runners = []
    for host, port, ingress in (
        (cfg.api_bind, cfg.api_port, False),
        ("0.0.0.0", INGRESS_PORT, True),
    ):
        web_runner = web.AppRunner(
            create_app(controller, updater, public_key, settings, ingress=ingress)
        )
        await web_runner.setup()
        await web.TCPSite(web_runner, host, port).start()
        runners.append(web_runner)
    _LOG.info("API on %s:%s, Ingress page on port %s", cfg.api_bind, cfg.api_port, INGRESS_PORT)

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)

    try:
        await ts.wait_ready()
        await ts.up()
        tasks = [
            asyncio.create_task(controller.run(cfg.reconcile_interval)),
            asyncio.create_task(
                updater.run(lambda: controller.desired.auto_update, UPDATE_INTERVAL)
            ),
        ]
        await stop.wait()
        for task in tasks:
            task.cancel()
        for task in tasks:
            with contextlib.suppress(asyncio.CancelledError):
                await task
    finally:
        _LOG.info("Stopping: restoring the TV's normal route")
        with contextlib.suppress(Exception):
            await asyncio.wait_for(controller.shutdown(), 15)
        await tv.close()
        for web_runner in runners:
            await web_runner.cleanup()
        await daemon.stop()
        await dns.stop()
        await ns.teardown()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
