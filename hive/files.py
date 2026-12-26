"""File access that stays inside the workspace and never overwrites unseen changes."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

READ_LIMIT = 60_000
SKIP_DIRS = {".git", ".hive", "node_modules", ".venv", "venv", "__pycache__"}


class Files:
    """One agent's view of the shared workspace."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.seen: dict[Path, str] = {}

    def resolve(self, path: str, write: bool = False) -> Path:
        full = (self.root / path).resolve()
        if not full.is_relative_to(self.root):
            raise ValueError(f"{path} is outside the workspace")
        if write and full.is_relative_to(self.root / ".hive"):
            raise ValueError(".hive is reserved for the framework")
        return full

    @staticmethod
    def _digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    def list(self, path: str = ".") -> str:
        found = []
        for folder, dirs, names in os.walk(self.resolve(path)):
            dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
            for name in sorted(names):
                found.append((Path(folder) / name).relative_to(self.root).as_posix())
                if len(found) == 1000:
                    return "\n".join(found) + "\n... [more files not shown]"
        return "\n".join(found) or "(no files)"

    def read(self, path: str, offset: int = 1, limit: int = 2000) -> str:
        full = self.resolve(path)
        data = full.read_bytes()
        if b"\0" in data[:8000] and not data.startswith((b"\xff\xfe", b"\xfe\xff")):
            raise ValueError(f"{path} is not a text file. For an image or PDF use view_file.")
        text = data.decode("utf-16" if data.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8", "replace")
        self.seen[full] = self._digest(full)
        lines = text.splitlines(keepends=True)
        start = max(offset, 1) - 1
        part = "".join(lines[start : start + limit])
        note = ""
        if len(part) > READ_LIMIT:
            part, note = part[:READ_LIMIT], "\n... [cut: output limit reached, use a smaller range]"
        elif start + limit < len(lines):
            note = f"\n... [{len(lines) - start - limit} more lines]"
        return (part + note) or "(empty)"

    def write(self, path: str, content: str) -> str:
        full = self.resolve(path, write=True)
        if full.exists() and self.seen.get(full) != self._digest(full):
            raise ValueError(
                f"{path} exists and you have not read its current version. A teammate may have changed it. "
                "Read it first, then write."
            )
        full.parent.mkdir(parents=True, exist_ok=True)
        full.write_bytes(content.encode("utf-8"))
        self.seen[full] = self._digest(full)
        return f"wrote {path}"

    def edit(self, path: str, old: str, new: str) -> str:
        full = self.resolve(path, write=True)
        before = full.read_bytes()
        count = before.count(old.encode("utf-8")) if old else 0
        if count != 1:
            raise ValueError(f"old text must match exactly once in {path}; it matched {count} times")
        current = self.seen.get(full) == self._digest(full)
        full.write_bytes(before.replace(old.encode("utf-8"), new.encode("utf-8")))
        if current:
            self.seen[full] = self._digest(full)
        return f"edited {path}"
