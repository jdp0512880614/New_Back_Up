"""The control room: a local web page that starts, watches and steers runs.

Each run is its own `hive` process. This server only reads its log and leaves
notes in its state folder, so it can also watch runs started from a terminal,
and closing it does not stop them.

The page can start agents that run commands, so other websites must not be able
to use it: it listens on this computer only, checks the Host header, and needs a
secret token to change anything. What agents build is shown from separate ports,
which makes it a different site that cannot reach the token.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from hive.cli import new_workspace
from hive.files import Files

WEB = Path(__file__).parent / "web"
STATIC = ("app.js", "brain.js", "brain.bin", "style.css", "icon.svg", "geist.woff2", "geist-mono.woff2")
EFFORTS = ("low", "medium", "high", "xhigh", "max")
CHUNK = 1_000_000
ALIVE_SECONDS = 15
# Written out because Windows takes these from the registry, where they are often wrong.
TYPES = {
    ".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".js": "text/javascript; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".json": "application/json",
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".ico": "image/x-icon", ".woff2": "font/woff2", ".woff": "font/woff",
    ".wasm": "application/wasm", ".mp3": "audio/mpeg", ".mp4": "video/mp4", ".txt": "text/plain; charset=utf-8",
    ".csv": "text/csv; charset=utf-8", ".pdf": "application/pdf",
}
CSP = (
    "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; font-src 'self'; "
    "frame-src http://127.0.0.1:*; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)


class Refused(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Runs:
    """The builds folder, as the page sees it."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True)
        self.processes: dict[str, subprocess.Popen] = {}
        self.previews: dict[str, ThreadingHTTPServer] = {}
        self.lock = threading.Lock()

    def folder(self, run: str) -> Path:
        path = self.root / run
        if path.parent != self.root or run in ("", ".", "..") or not (path / ".hive").is_dir():
            raise Refused(404, "no such build")
        return path

    def running(self, run: str) -> bool:
        process = self.processes.get(run)
        if process and process.poll() is None:
            return True
        try:
            return time.time() - (self.root / run / ".hive" / "alive").stat().st_mtime < ALIVE_SECONDS
        except OSError:
            return False

    def list(self) -> list[dict]:
        found = []
        for path in self.root.iterdir():
            state = path / ".hive"
            if not state.is_dir():
                continue
            request, log = state / "request.txt", state / "log.jsonl"
            last = self._last_event(log)
            running = self.running(path.name)
            status = "running" if running else "done" if last.get("ok") else "unfinished"
            found.append({
                "id": path.name,
                "request": request.read_text(encoding="utf-8", errors="replace")[:300] if request.exists() else path.name,
                "status": status,
                "changed": (log if log.exists() else state).stat().st_mtime,
            })
        return sorted(found, key=lambda r: r["changed"], reverse=True)

    @staticmethod
    def _last_event(log: Path) -> dict:
        try:
            with log.open("rb") as f:
                f.seek(max(0, log.stat().st_size - 200_000))
                return json.loads(f.read().splitlines()[-1])
        except (OSError, IndexError, ValueError):
            return {}

    def events(self, run: str, after: int) -> dict:
        # Checked first: a run that ends in between has then already written its last event.
        running = self.running(run)
        log = self.folder(run) / ".hive" / "log.jsonl"
        events, size, full = [], after, False
        if log.exists():
            with log.open("rb") as f:
                f.seek(after)
                data = f.read(CHUNK)
                while data and b"\n" not in data and (more := f.read(CHUNK)):
                    data += more
            full = len(data) >= CHUNK
            data = data[: data.rfind(b"\n") + 1]  # a line may be only half written
            size = after + len(data)
            for line in data.splitlines():
                try:
                    events.append(json.loads(line))
                except ValueError:
                    pass
        problem = ""
        if not running and not events and not after:
            output = self.folder(run) / ".hive" / "process.log"
            problem = output.read_text(encoding="utf-8", errors="replace")[-2000:] if output.exists() else ""
        return {"events": events, "next": size, "more": full,
                "running": running, "problem": problem}

    def start(self, options: dict) -> str:
        request = str(options.get("request") or "").strip()
        effort = options.get("effort") or "medium"
        try:
            budget = float(options.get("budget") or 10)
        except (TypeError, ValueError):
            budget = 0
        if not 0 < budget <= 1000:
            raise Refused(400, "The budget must be between $0 and $1000.")
        if effort not in EFFORTS:
            raise Refused(400, "Unknown effort level.")
        command = [sys.executable, "-m", "hive", "--budget", str(budget), "--effort", effort]
        for key, flag in (("model", "--model"), ("worker_model", "--worker-model")):
            if value := options.get(key):
                if not re.fullmatch(r"[A-Za-z0-9][\w.-]*", str(value)):
                    raise Refused(400, "Unknown model.")
                command += [flag, value]

        with self.lock:
            if run := options.get("run"):
                folder = self.folder(str(run))
                if self.running(folder.name):
                    raise Refused(409, "That build is still running.")
            else:
                if not request:
                    raise Refused(400, "Say what to build first.")
                folder = new_workspace(self.root, request)
                (folder / ".hive").mkdir(parents=True)
            state = folder / ".hive"
            if request:
                (state / "request.txt").write_text(request, encoding="utf-8")
            flags = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {"start_new_session": True}
            with (state / "process.log").open("wb") as output:
                self.processes[folder.name] = subprocess.Popen(
                    [*command, "--dir", str(folder)], cwd=self.root, stdin=subprocess.DEVNULL,
                    stdout=output, stderr=subprocess.STDOUT, **flags,
                )
        return folder.name

    def stop(self, run: str) -> None:
        state = self.folder(run) / ".hive"
        if self.running(run):
            (state / "stop").touch()

    def message(self, run: str, text: str) -> None:
        state = self.folder(run) / ".hive"
        if not text.strip():
            raise Refused(400, "Write a message first.")
        if not self.running(run):
            raise Refused(409, "That build is not running.")
        inbox = state / "inbox"
        inbox.mkdir(exist_ok=True)
        draft = inbox / f"{time.time_ns()}.part"
        draft.write_text(text, encoding="utf-8")
        draft.rename(draft.with_suffix(".txt"))  # so the run never reads half a message

    def preview(self, run: str) -> dict:
        folder = self.folder(run)
        pages = [f for f in Files(folder).list().splitlines() if f.lower().endswith((".html", ".htm"))]
        pages.sort(key=lambda p: (not p.lower().endswith("index.html"), p.count("/"), p))
        if not pages:
            return {"pages": []}
        with self.lock:
            if run not in self.previews:
                self.previews[run] = listen(0, preview_handler(folder))
        return {"pages": pages[:50], "origin": origin(self.previews[run])}

    def open_folder(self, run: str) -> None:
        folder = self.folder(run)
        if os.name == "nt":
            os.startfile(folder)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(folder)])


def origin(server: ThreadingHTTPServer) -> str:
    return f"http://127.0.0.1:{server.server_port}"


def listen(port: int, handler) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", port), handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


class Handler(BaseHTTPRequestHandler):
    csp = ""

    def log_message(self, *args):
        pass

    def send(self, status: int, body: bytes, kind: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if self.csp:
            self.send_header("Content-Security-Policy", self.csp)
        self.end_headers()
        self.wfile.write(body)

    def handle_safely(self, action) -> None:
        try:
            # A hostile site can point its own name at 127.0.0.1; the Host header gives it away.
            if self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}":
                raise Refused(403, "wrong host")
            action()
        except Refused as error:
            self.send(error.status, json.dumps({"error": str(error)}).encode(), "application/json")
        except (BrokenPipeError, ConnectionError):
            pass
        except (OSError, ValueError) as error:
            self.send(400, json.dumps({"error": str(error)}).encode(), "application/json")


def preview_handler(folder: Path):
    class Preview(Handler):
        def do_GET(self):
            self.handle_safely(self.file)

        def file(self):
            path = unquote(urlsplit(self.path).path).lstrip("/") or "index.html"
            full = Files(folder).resolve(path)
            if full.is_dir():
                full /= "index.html"
            hidden = any(part.startswith(".") for part in full.relative_to(folder.resolve()).parts)
            if hidden or not full.is_file():
                raise Refused(404, "not found")
            self.send(200, full.read_bytes(), TYPES.get(full.suffix.lower(), "application/octet-stream"))

    return Preview


def control_handler(runs: Runs, token: str):
    class Control(Handler):
        csp = CSP

        def do_GET(self):
            self.handle_safely(self.get)

        def do_POST(self):
            self.handle_safely(self.post)

        def json(self, value) -> None:
            self.send(200, json.dumps(value).encode(), "application/json")

        def get(self):
            url = urlsplit(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            match [unquote(p) for p in url.path.strip("/").split("/")]:
                case [""]:
                    page = (WEB / "index.html").read_text(encoding="utf-8").replace("{{token}}", token)
                    self.send(200, page.encode(), TYPES[".html"])
                case [name] if name in STATIC:
                    self.send(200, (WEB / name).read_bytes(), TYPES.get(Path(name).suffix, "application/octet-stream"))
                case ["api", "runs"]:
                    self.json({"runs": runs.list(), "key": bool(os.environ.get("ANTHROPIC_API_KEY"))})
                case ["api", "runs", run, "events"]:
                    self.json(runs.events(run, max(0, int(query.get("after", 0)))))
                case ["api", "runs", run, "files"]:
                    self.json({"files": Files(runs.folder(run)).list().splitlines()})
                case ["api", "runs", run, "shot", name] if re.fullmatch(r"shot-\d+\.jpg", name):
                    self.send(200, (runs.folder(run) / ".hive" / name).read_bytes(), TYPES[".jpg"])
                case ["api", "runs", run, "file"]:
                    self.json({"text": Files(runs.folder(run)).read(query.get("path", ""))})
                case _:
                    raise Refused(404, "not found")

        def post(self):
            # Read first: answering with the body unread can reset the connection.
            length = int(self.headers.get("Content-Length") or 0)
            if length > 1_000_000:
                self.close_connection = True
                raise Refused(413, "That is too long.")
            raw = self.rfile.read(length)
            if not secrets.compare_digest(self.headers.get("X-Hive-Token") or "", token):
                raise Refused(403, "This page is out of date. Reload it.")
            body = json.loads(raw or b"{}")
            if not isinstance(body, dict):
                raise Refused(400, "expected an object")
            match [unquote(p) for p in urlsplit(self.path).path.strip("/").split("/")]:
                case ["api", "runs"]:
                    self.json({"id": runs.start(body)})
                case ["api", "runs", run, "stop"]:
                    self.json({"ok": runs.stop(run) is None})
                case ["api", "runs", run, "message"]:
                    self.json({"ok": runs.message(run, str(body.get("text") or "")) is None})
                case ["api", "runs", run, "preview"]:
                    self.json(runs.preview(run))
                case ["api", "runs", run, "open"]:
                    self.json({"ok": runs.open_folder(run) is None})
                case _:
                    raise Refused(404, "not found")

    return Control


def serve(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="hive ui", description="Open the control room in your browser.")
    p.add_argument("--dir", type=Path, default=Path("builds"), help="folder that holds the builds (default: builds)")
    p.add_argument("--port", type=int, default=4747)
    p.add_argument("--no-browser", action="store_true", help="only print the address")
    args = p.parse_args(argv)

    handler = control_handler(Runs(args.dir), secrets.token_urlsafe(32))
    try:
        server = listen(args.port, handler)
    except OSError:
        server = listen(0, handler)  # already in use
    print(f"Control room: {origin(server)}\nClose this window to close it. Builds that are running keep going.", flush=True)
    if not args.no_browser:
        webbrowser.open(origin(server))
    try:
        while True:
            time.sleep(3600)
    except KeyboardInterrupt:
        return 0
