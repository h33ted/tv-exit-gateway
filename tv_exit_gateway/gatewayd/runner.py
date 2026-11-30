"""Thin async wrapper around subprocesses, behind a protocol so tests can fake it."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class Result:
    rc: int
    stdout: str
    stderr: str


class CommandError(RuntimeError):
    def __init__(self, argv: tuple[str, ...], result: Result) -> None:
        self.argv = argv
        self.result = result
        detail = (result.stderr or result.stdout).strip().splitlines()
        super().__init__(f"{' '.join(argv)} -> rc={result.rc}: {detail[-1] if detail else ''}")


class Runner(Protocol):
    async def run(self, *argv: str, check: bool = True, timeout: float = 30) -> Result: ...


class SubprocessRunner:
    async def run(self, *argv: str, check: bool = True, timeout: float = 30) -> Result:
        proc = await asyncio.create_subprocess_exec(
            *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        try:
            out, err = await asyncio.wait_for(proc.communicate(), timeout)
        except TimeoutError:
            proc.kill()
            await proc.wait()
            raise CommandError(argv, Result(-1, "", f"timed out after {timeout}s")) from None
        result = Result(
            proc.returncode if proc.returncode is not None else -1,
            out.decode(errors="replace"),
            err.decode(errors="replace"),
        )
        if check and result.rc != 0:
            raise CommandError(argv, result)
        return result
