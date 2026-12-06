from __future__ import annotations

import asyncio
import hashlib
import io
import tarfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from gatewayd.updater import (
    UpdateError,
    Updater,
    UpdateStatus,
    extract_binaries,
    parse_version,
)

BASE = "https://pkgs.example/stable/"


def make_tgz(version: str, members: tuple[str, ...] = ("tailscale", "tailscaled")) -> bytes:
    """A release-shaped tarball whose 'binaries' just contain the version text."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name in (*members, "systemd/tailscaled.service"):
            data = version.encode()
            info = tarfile.TarInfo(f"tailscale_{version}_amd64/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


@dataclass
class FakeHttp:
    version: str
    tgz: bytes
    sha: str | None = None
    downloads: int = 0

    async def get_json(self, url: str) -> Any:
        assert url == f"{BASE}?mode=json"
        return {
            "TarballsVersion": self.version,
            "Tarballs": {"amd64": f"tailscale_{self.version}_amd64.tgz"},
        }

    async def get_text(self, url: str) -> str:
        return (self.sha or hashlib.sha256(self.tgz).hexdigest()) + "\n"

    async def download(self, url: str, dest: Path) -> None:
        self.downloads += 1
        await asyncio.to_thread(dest.write_bytes, self.tgz)


@dataclass
class FakeTailscale:
    bin_dir: Path
    broken: set[str] = field(default_factory=set)

    def daemon_argv(self) -> tuple[str, ...]:
        return (str(self.bin_dir / "tailscaled"),)

    async def wait_ready(self, timeout: float = 30) -> None:
        if (self.bin_dir / "tailscale").read_text() in self.broken:
            raise RuntimeError("socket never appeared")

    async def binary_version(self, bin_dir: Path) -> str:
        return (bin_dir / "tailscale").read_text() + "\n  tailscale commit: abc\n"


@dataclass
class FakeDaemon:
    argv: tuple[str, ...] = ()
    restarts: list[tuple[str, ...]] = field(default_factory=list)

    def set_argv(self, argv: tuple[str, ...]) -> None:
        self.argv = argv

    async def restart(self) -> None:
        self.restarts.append(self.argv)


def bundled(tmp_path: Path, version: str = "1.104.7") -> Path:
    d = tmp_path / "bundled"
    d.mkdir(parents=True)
    for name in ("tailscale", "tailscaled"):
        (d / name).write_text(version)
    return d


def make(
    tmp_path: Path, latest: str, sha: str | None = None
) -> tuple[Updater, FakeTailscale, FakeDaemon, FakeHttp]:
    seed = bundled(tmp_path)
    ts = FakeTailscale(seed)
    daemon = FakeDaemon()
    http = FakeHttp(latest, make_tgz(latest), sha)
    up = Updater(
        ts, daemon, asyncio.Lock(), http, tmp_path / "store", seed, arch="amd64", base_url=BASE
    )
    return up, ts, daemon, http


def test_parse_version() -> None:
    assert parse_version("1.106.4\n  tailscale commit: x") == (1, 106, 4)
    assert parse_version("v1.2.3-t1234") == (1, 2, 3)
    assert parse_version("1.10.0") > parse_version("1.9.9")
    with pytest.raises(UpdateError):
        parse_version("garbage")


def test_update_available() -> None:
    assert UpdateStatus(installed="1.104.7", latest="1.106.4").update_available
    assert not UpdateStatus(installed="1.106.4", latest="1.106.4").update_available
    assert not UpdateStatus(installed="1.106.4").update_available


def test_extract_requires_both_binaries(tmp_path: Path) -> None:
    tgz = tmp_path / "t.tgz"
    tgz.write_bytes(make_tgz("1.0.0", members=("tailscale",)))
    with pytest.raises(UpdateError):
        extract_binaries(tgz, tmp_path / "out")


async def test_prepare_uses_bundled_when_nothing_downloaded(tmp_path: Path) -> None:
    up, ts, _, _ = make(tmp_path, "1.106.4")
    await up.prepare()
    assert ts.bin_dir == tmp_path / "bundled"
    assert up.status.installed == "1.104.7"


async def test_install_switches_and_survives_restart(tmp_path: Path) -> None:
    up, ts, daemon, _ = make(tmp_path, "1.106.4")
    await up.prepare()
    assert await up.install() is True
    new_dir = tmp_path / "store" / "1.106.4"
    assert ts.bin_dir == new_dir
    assert daemon.restarts == [(str(new_dir / "tailscaled"),)]
    assert up.status.installed == "1.106.4"
    assert (tmp_path / "store" / "current").resolve() == new_dir

    # Next start: the downloaded copy beats the older bundled seed.
    up2, ts2, _, _ = make(tmp_path / "again", "1.106.4")
    up2._store = tmp_path / "store"  # same /data as before
    await up2.prepare()
    assert ts2.bin_dir == new_dir
    assert up2.status.installed == "1.106.4"


async def test_install_noop_when_current(tmp_path: Path) -> None:
    up, _, daemon, http = make(tmp_path, "1.104.7")
    await up.prepare()
    assert await up.install() is False
    assert http.downloads == 0
    assert daemon.restarts == []


async def test_checksum_mismatch_changes_nothing(tmp_path: Path) -> None:
    up, ts, daemon, _ = make(tmp_path, "1.106.4", sha="0" * 64)
    await up.prepare()
    with pytest.raises(UpdateError, match="checksum"):
        await up.install()
    assert ts.bin_dir == tmp_path / "bundled"
    assert daemon.restarts == []
    assert up.status.error is not None and "checksum" in up.status.error
    assert not up.status.in_progress


async def test_failed_start_rolls_back(tmp_path: Path) -> None:
    up, ts, daemon, _ = make(tmp_path, "1.106.4")
    ts.broken = {"1.106.4"}
    await up.prepare()
    with pytest.raises(UpdateError, match="rolled back"):
        await up.install()
    assert ts.bin_dir == tmp_path / "bundled"
    assert len(daemon.restarts) == 2  # new, then back to the old one
    assert daemon.argv == (str(tmp_path / "bundled" / "tailscaled"),)
    assert up.status.installed == "1.104.7"
    assert not (tmp_path / "store" / "current").exists()


async def test_install_holds_the_controller_lock(tmp_path: Path) -> None:
    up, _, daemon, _ = make(tmp_path, "1.106.4")
    await up.prepare()
    seen: list[bool] = []
    original = daemon.restart

    async def restart() -> None:
        seen.append(up._lock.locked())
        await original()

    daemon.restart = restart  # type: ignore[method-assign]
    await up.install()
    assert seen == [True]
