"""Runs shell commands for agents, without your credentials and without leaving strays."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import subprocess
import tempfile
from pathlib import Path

WINDOWS = os.name == "nt"
SHELL_NAME = "Windows PowerShell 5.1 (it has no && or ||)" if WINDOWS else "bash"
SECRET_NAME = re.compile(r"ANTHROPIC|KEY|TOKEN|SECRET|PASSW|CREDENTIAL", re.I)
OUTPUT_LIMIT = 20_000
FLOOD_BYTES = 200_000_000  # a command stuck printing would otherwise fill the disk
FLOOD_NOTE = "\n[killed: it printed more than 200 MB]"
# Windows PowerShell 5.1 otherwise reads, writes and prints text in old encodings, which garbles it.
POWERSHELL_UTF8 = (
    "try { [Console]::OutputEncoding = New-Object Text.UTF8Encoding $false } catch {}; "
    "$OutputEncoding = New-Object Text.UTF8Encoding $false; "
    "$PSDefaultParameterValues['Get-Content:Encoding'] = 'UTF8'; "
    "$PSDefaultParameterValues['Out-File:Encoding'] = 'UTF8'\n"
)
# Pass on a program's own exit code, and fail when a cmdlet fails or a program does not exist.
POWERSHELL_EXIT = "\n$ok = $?; if ($LASTEXITCODE) { exit $LASTEXITCODE }; if (-not $ok) { exit 1 }"


def clip(path: Path, limit: int = OUTPUT_LIMIT) -> str:
    """Read a file, keeping only its start and end when it is long."""
    size = path.stat().st_size
    with path.open("rb") as f:
        if size <= limit:
            return f.read().decode("utf-8", "replace")
        head = f.read(limit // 2)
        f.seek(size - limit // 2)
        tail = f.read()
    cut = size - len(head) - len(tail)
    return f"{head.decode('utf-8', 'replace')}\n... [{cut} bytes cut] ...\n{tail.decode('utf-8', 'replace')}"


def kill_tree(proc) -> None:
    try:
        if WINDOWS:
            if proc.returncode is None:
                subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        else:
            os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


class Shell:
    def __init__(self, cwd: Path, log_dir: Path, pass_env: tuple[str, ...] = ()):
        self.cwd = cwd
        self.log_dir = log_dir
        self.env = {k: v for k, v in os.environ.items() if k in pass_env or not SECRET_NAME.search(k)}
        self.env["PYTHONUTF8"] = "1"
        self.background: list = []
        self.count = 0

    async def _spawn(self, command: str, output):
        if WINDOWS:
            command = POWERSHELL_UTF8 + command + POWERSHELL_EXIT
            argv = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", command]
        else:
            argv = ["bash", "-c", command]
        return await asyncio.create_subprocess_exec(
            *argv,
            cwd=self.cwd,
            env=self.env,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=output,
            stderr=asyncio.subprocess.STDOUT,
            start_new_session=not WINDOWS,
        )

    async def run(self, command: str, timeout: int = 120) -> tuple[int | None, str]:
        """Return (exit code, output). The exit code is None on a timeout."""
        # Output goes to a file, not a pipe: a child left running would hold a pipe open.
        fd, name = tempfile.mkstemp(prefix="hive-")
        path = Path(name)
        try:
            with os.fdopen(fd, "wb") as output:
                proc = await self._spawn(command, output)
                try:
                    code = await asyncio.wait_for(self._finish(proc, path), timeout)
                except asyncio.TimeoutError:
                    code = None
                finally:
                    kill_tree(proc)
            if code is None:
                await proc.wait()
            flooded = path.stat().st_size > FLOOD_BYTES
            return (code or 1, clip(path) + FLOOD_NOTE) if flooded else (code, clip(path))
        finally:
            try:
                path.unlink()
            except OSError:  # Windows: a stray child still has it open
                pass

    @staticmethod
    async def _finish(proc, path: Path) -> int:
        waiting = asyncio.ensure_future(proc.wait())
        try:
            while not (await asyncio.wait({waiting}, timeout=0.2))[0]:
                if path.stat().st_size > FLOOD_BYTES:
                    kill_tree(proc)
            return waiting.result()
        finally:
            waiting.cancel()

    async def start(self, command: str) -> tuple[int, Path]:
        """Start a long-running command. Return its pid and log file."""
        self.count += 1
        log = self.log_dir / f"background-{self.count}.log"
        with log.open("wb") as output:
            proc = await self._spawn(command, output)
        self.background.append((proc, log))
        return proc.pid, log

    def stop_floods(self) -> None:
        for proc, log in list(self.background):
            if log.stat().st_size > FLOOD_BYTES:
                self.background.remove((proc, log))
                kill_tree(proc)
                with log.open("r+b") as f:
                    f.truncate(OUTPUT_LIMIT)
                    f.seek(0, os.SEEK_END)
                    f.write(FLOOD_NOTE.encode())

    async def stop_background(self) -> None:
        procs, self.background = [proc for proc, _ in self.background], []
        for proc in procs:
            kill_tree(proc)
        for proc in procs:
            await proc.wait()
