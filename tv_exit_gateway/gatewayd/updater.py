"""Keep the gateway's tailscale/tailscaled current without rebuilding the add-on.

The image ships one Tailscale release as a seed. Newer releases are downloaded
from Tailscale's package index into /data, checked against the published
SHA-256, smoke-tested, and only then swapped in. If the new tailscaled does not
come up, the previous binaries are restored.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import platform
import shutil
import tarfile
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import aiohttp

_LOG = logging.getLogger(__name__)

PKGS_URL = "https://pkgs.tailscale.com/stable/"
BINARIES = ("tailscale", "tailscaled")
_ARCH = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}


class UpdateError(RuntimeError):
    pass


def parse_version(text: str) -> tuple[int, ...]:
    """'1.106.4' or the multi-line `tailscale version` output -> (1, 106, 4)."""
    lines = text.strip().splitlines()
    head = lines[0].strip().lstrip("v").split("-")[0] if lines else ""
    try:
        return tuple(int(part) for part in head.split("."))
    except ValueError as err:
        raise UpdateError(f"cannot parse version from {text[:40]!r}") from err


def version_str(version: tuple[int, ...]) -> str:
    return ".".join(str(p) for p in version)


def host_arch() -> str:
    machine = platform.machine().lower()
    if machine not in _ARCH:
        raise UpdateError(f"unsupported architecture {machine}")
    return _ARCH[machine]


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def extract_binaries(tgz: Path, dest: Path) -> None:
    """Extract only tailscale and tailscaled, flattened, from a release tarball."""
    dest.mkdir(parents=True, exist_ok=True)
    found: set[str] = set()
    with tarfile.open(tgz, "r:gz") as tar:
        for member in tar.getmembers():
            name = Path(member.name).name
            if name not in BINARIES or not member.isfile():
                continue
            src = tar.extractfile(member)
            if src is None:
                continue
            target = dest / name
            with src, target.open("wb") as out:
                shutil.copyfileobj(src, out)
            target.chmod(0o755)
            found.add(name)
    missing = set(BINARIES) - found
    if missing:
        raise UpdateError(f"tarball lacks {', '.join(sorted(missing))}")


def _replace_dir(src: Path, dest: Path) -> None:
    if dest.exists():
        shutil.rmtree(dest)
    os.replace(src, dest)


def atomic_symlink(target: Path, link: Path) -> None:
    tmp = link.with_name(f".{link.name}.tmp")
    if tmp.is_symlink() or tmp.exists():
        tmp.unlink()
    tmp.symlink_to(target)
    os.replace(tmp, link)


class Http(Protocol):
    async def get_json(self, url: str) -> Any: ...
    async def get_text(self, url: str) -> str: ...
    async def download(self, url: str, dest: Path) -> None: ...


class AiohttpHttp:
    def __init__(self, timeout: float = 300) -> None:
        self._timeout = aiohttp.ClientTimeout(total=timeout)

    async def get_json(self, url: str) -> Any:
        async with aiohttp.ClientSession(timeout=self._timeout) as s, s.get(url) as r:
            r.raise_for_status()
            return await r.json(content_type=None)

    async def get_text(self, url: str) -> str:
        async with aiohttp.ClientSession(timeout=self._timeout) as s, s.get(url) as r:
            r.raise_for_status()
            return await r.text()

    async def download(self, url: str, dest: Path) -> None:
        async with aiohttp.ClientSession(timeout=self._timeout) as s, s.get(url) as r:
            r.raise_for_status()
            with dest.open("wb") as fh:
                async for chunk in r.content.iter_chunked(1 << 16):
                    fh.write(chunk)


class Daemon(Protocol):
    def set_argv(self, argv: tuple[str, ...]) -> None: ...
    async def restart(self) -> None: ...


class TailscaleBinaries(Protocol):
    bin_dir: Path

    def daemon_argv(self) -> tuple[str, ...]: ...
    async def wait_ready(self, timeout: float = 30) -> None: ...
    async def binary_version(self, bin_dir: Path) -> str: ...


@dataclass
class UpdateStatus:
    installed: str | None = None
    latest: str | None = None
    checked_at: float | None = None
    in_progress: bool = False
    error: str | None = None

    @property
    def update_available(self) -> bool:
        if not self.installed or not self.latest:
            return False
        return parse_version(self.latest) > parse_version(self.installed)

    def to_dict(self) -> dict[str, Any]:
        return {
            "version": self.installed,
            "latest_version": self.latest,
            "update_available": self.update_available,
            "update_in_progress": self.in_progress,
            "update_checked_at": self.checked_at,
            "update_error": self.error,
        }


class Updater:
    def __init__(
        self,
        tailscale: TailscaleBinaries,
        daemon: Daemon,
        lock: asyncio.Lock,
        http: Http,
        store: Path,
        bundled: Path,
        arch: str | None = None,
        base_url: str = PKGS_URL,
        ready_timeout: float = 45,
    ) -> None:
        self._ts = tailscale
        self._daemon = daemon
        self._lock = lock
        self._http = http
        self._store = store
        self._bundled = bundled
        self._arch = arch or host_arch()
        self._base = base_url
        self._ready_timeout = ready_timeout
        self._tarball: str | None = None
        self.status = UpdateStatus()

    @property
    def _current(self) -> Path:
        return self._store / "current"

    async def prepare(self) -> None:
        """Before tailscaled starts: use the newer of the bundled and downloaded copies."""
        self._store.mkdir(parents=True, exist_ok=True)
        chosen = self._bundled
        chosen_v = parse_version(await self._ts.binary_version(self._bundled))
        if self._current.is_symlink():
            downloaded = self._current.resolve()
            try:
                v = parse_version(await self._ts.binary_version(downloaded))
            except Exception as err:  # broken download must never block start-up
                _LOG.warning("Ignoring downloaded tailscale in %s: %s", downloaded, err)
            else:
                if v > chosen_v:
                    chosen, chosen_v = downloaded, v
        self._ts.bin_dir = chosen
        self.status.installed = version_str(chosen_v)
        _LOG.info("Using tailscale %s from %s", self.status.installed, chosen)

    async def check(self) -> str:
        doc = await self._http.get_json(f"{self._base}?mode=json")
        latest = doc.get("TarballsVersion") if isinstance(doc, dict) else None
        tarball = (doc.get("Tarballs") or {}).get(self._arch) if isinstance(doc, dict) else None
        if not latest or not tarball:
            raise UpdateError(f"package index lists no tarball for {self._arch}")
        self._tarball = str(tarball)
        self.status.latest = str(latest)
        self.status.checked_at = time.time()
        return self.status.latest

    async def install(self) -> bool:
        """Install the latest release if newer. Returns True when something changed."""
        if self.status.in_progress:
            raise UpdateError("an update is already running")
        self.status.in_progress = True
        self.status.error = None
        try:
            await self.check()
            if not self.status.update_available:
                return False
            target = self._store / str(self.status.latest)
            await self._fetch(target)
            async with self._lock:  # pause reconciling while tailscaled restarts
                await self._switch(target)
            return True
        except Exception as err:
            self.status.error = str(err)
            raise
        finally:
            self.status.in_progress = False

    async def _fetch(self, target: Path) -> None:
        assert self._tarball is not None
        url = self._base + self._tarball
        with tempfile.TemporaryDirectory(dir=self._store) as tmp:
            tgz = Path(tmp) / "tailscale.tgz"
            expected = (await self._http.get_text(url + ".sha256")).split()[0].lower()
            await self._http.download(url, tgz)
            actual = await asyncio.to_thread(sha256_file, tgz)
            if actual != expected:
                raise UpdateError(f"checksum mismatch for {self._tarball}")
            staging = Path(tmp) / "bin"
            await asyncio.to_thread(extract_binaries, tgz, staging)
            got = version_str(parse_version(await self._ts.binary_version(staging)))
            if got != self.status.latest:
                raise UpdateError(f"downloaded binary reports {got}, expected {self.status.latest}")
            await asyncio.to_thread(_replace_dir, staging, target)

    async def _restart_with(self, bin_dir: Path) -> None:
        self._ts.bin_dir = bin_dir
        self._daemon.set_argv(self._ts.daemon_argv())
        await self._daemon.restart()
        await self._ts.wait_ready(self._ready_timeout)

    async def _switch(self, target: Path) -> None:
        previous = self._ts.bin_dir
        _LOG.info("Switching tailscale %s -> %s", self.status.installed, self.status.latest)
        try:
            await self._restart_with(target)
        except Exception as err:
            _LOG.error("tailscaled %s did not come up (%s); rolling back", self.status.latest, err)
            await self._restart_with(previous)
            raise UpdateError(
                f"tailscaled {self.status.latest} failed to start; rolled back"
            ) from err
        atomic_symlink(target, self._current)
        self.status.installed = self.status.latest
        self._prune(keep={target, previous})

    def _prune(self, keep: set[Path]) -> None:
        for entry in self._store.iterdir():
            if entry.is_dir() and not entry.is_symlink() and entry not in keep:
                shutil.rmtree(entry, ignore_errors=True)

    async def run(
        self, auto_update: Callable[[], bool], interval: float, delay: float = 60
    ) -> None:
        """Daily check; installs automatically when auto_update() says so."""
        await asyncio.sleep(delay)
        while True:
            try:
                await self.check()
                if auto_update() and self.status.update_available:
                    _LOG.info("Auto-updating tailscale to %s", self.status.latest)
                    await self.install()
            except Exception as err:
                self.status.error = str(err)
                _LOG.warning("Tailscale update check failed: %s", err)
            await asyncio.sleep(interval)
