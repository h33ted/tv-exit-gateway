"""Supervision of long-running child processes (tailscaled, dnsmasq)."""

from __future__ import annotations

import asyncio
import contextlib
import logging

_LOG = logging.getLogger(__name__)


class ManagedProcess:
    def __init__(self, name: str, argv: tuple[str, ...]) -> None:
        self.name = name
        self._argv = argv
        self._proc: asyncio.subprocess.Process | None = None
        self._task: asyncio.Task[None] | None = None
        self._stopping = False
        self._log = logging.getLogger(f"gatewayd.{name}")

    def start(self) -> None:
        self._stopping = False
        self._task = asyncio.create_task(self._supervise(), name=f"supervise-{self.name}")

    async def _supervise(self) -> None:
        backoff = 1.0
        while not self._stopping:
            self._proc = await asyncio.create_subprocess_exec(
                *self._argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
            )
            started = asyncio.get_running_loop().time()
            assert self._proc.stdout is not None
            async for line in self._proc.stdout:
                self._log.debug("%s", line.decode(errors="replace").rstrip())
            rc = await self._proc.wait()
            if self._stopping:
                return
            if asyncio.get_running_loop().time() - started > 60:
                backoff = 1.0
            _LOG.warning("%s exited with %s; restarting in %.0fs", self.name, rc, backoff)
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 30.0)

    def set_argv(self, argv: tuple[str, ...]) -> None:
        """Takes effect at the next (re)start."""
        self._argv = argv

    async def restart(self) -> None:
        await self.stop()
        self.start()

    async def stop(self, grace: float = 10) -> None:
        self._stopping = True
        proc = self._proc
        if proc is not None and proc.returncode is None:
            proc.terminate()
            try:
                await asyncio.wait_for(proc.wait(), grace)
            except TimeoutError:
                proc.kill()
                await proc.wait()
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task


def dnsmasq_argv(
    exec_prefix: tuple[str, ...], listen_ip: str, upstreams: tuple[str, ...]
) -> tuple[str, ...]:
    return (
        *exec_prefix,
        "dnsmasq",
        "--keep-in-foreground",
        "--log-facility=-",
        "--user=root",
        "--no-resolv",
        "--no-hosts",
        "--bind-interfaces",
        "--listen-address=127.0.0.1",
        f"--listen-address={listen_ip}",
        "--cache-size=1000",
        *(f"--server={u}" for u in upstreams),
    )
