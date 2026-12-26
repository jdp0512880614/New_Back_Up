"""Command line: hive "what you want built", or hive ui for the control room."""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
import time
from pathlib import Path

import anthropic
from anthropic import AsyncAnthropic

from hive.team import Options, Team

ADDED = "\n\n[Asked for later]\n"
NO_CREDENTIALS = """\
No working Claude API credentials. Set your key, then open a new terminal:
  PowerShell:  [Environment]::SetEnvironmentVariable("ANTHROPIC_API_KEY", "your-key", "User")
  bash:        export ANTHROPIC_API_KEY=your-key
"""


def positive(value: str) -> float:
    number = float(value)
    if not number > 0:
        raise argparse.ArgumentTypeError("must be more than 0")
    return number


def parse(argv: list[str] | None) -> tuple[argparse.Namespace, argparse.ArgumentParser]:
    p = argparse.ArgumentParser(prog="hive", description="A team of Claude agents that builds what you ask for.")
    p.add_argument("request", nargs="*", help="what to build")
    p.add_argument("--file", type=Path, help="read the request from a text file")
    p.add_argument("--dir", type=Path, help="folder to build in; an existing one is continued or changed")
    p.add_argument("--budget", type=positive, default=10.0, help="stop at about this many US dollars (default 10)")
    p.add_argument("--model", default="claude-opus-5-6", help="model for the lead and reviewer")
    p.add_argument("--worker-model", help="model for teammates (default: same as --model)")
    p.add_argument("--effort", default="medium", choices=["low", "medium", "high", "xhigh", "max"])
    p.add_argument("--pass-env", action="append", default=[], metavar="NAME",
                   help="let agents' commands see this secret environment variable (repeatable)")
    return p.parse_args(argv), p


def new_workspace(root: Path, request: str) -> Path:
    slug = "-".join(re.findall(r"[a-z0-9]+", request.lower())[:5])[:40] or "build"
    return root / f"{slug}-{time.strftime('%Y%m%d-%H%M%S')}"


def whole_request(state: Path, added: str = "") -> str:
    """Everything asked for in a build so far, oldest first, with anything new at the end."""
    saved, log = state / "request.txt", state / "log.jsonl"
    text = saved.read_text(encoding="utf-8", errors="replace").strip() if saved.exists() else ""
    try:  # older versions replaced the first request with the latest one
        with log.open(encoding="utf-8") as f:
            first = json.loads(f.readline())
        if first["kind"] == "start" and first["text"].strip() not in text:
            text = f"{first['text'].strip()}{ADDED}{text}" if text else first["text"].strip()
    except (OSError, ValueError, KeyError):
        pass
    added = added.strip()
    return f"{text}{ADDED}{added}" if text and added and added not in text else text or added


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["ui"]:
        from hive.ui import serve

        return serve(argv[1:])
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="replace")  # old Windows consoles cannot print everything
    args, parser = parse(argv)

    request = args.file.read_text(encoding="utf-8") if args.file else " ".join(args.request)
    if args.dir:
        request = whole_request(args.dir / ".hive", request)
    if not request.strip():
        parser.error('say what to build, for example: hive "a todo app with a web page"')

    workspace = (args.dir or new_workspace(Path("builds"), request)).resolve()
    try:
        return asyncio.run(build(request, workspace, args))
    except KeyboardInterrupt:
        print(f'\nStopped. Continue with: hive --dir "{workspace}"')
        return 130


async def build(request: str, workspace: Path, args: argparse.Namespace) -> int:
    options = Options(
        model=args.model,
        worker_model=args.worker_model,
        effort=args.effort,
        budget=args.budget,
        pass_env=tuple(args.pass_env),
    )
    async with AsyncAnthropic(max_retries=6) as client:
        team = Team(workspace, client, options)
        (team.state / "request.txt").write_text(request, encoding="utf-8")
        print(f"Building in {workspace}\n")
        try:
            result = await team.run(request)
        except anthropic.AuthenticationError:
            print(NO_CREDENTIALS, file=sys.stderr)
            return 2
        except TypeError as error:
            if "authentication" not in str(error):
                raise
            print(NO_CREDENTIALS, file=sys.stderr)
            return 2
        except anthropic.APIError as error:
            print(f'\nClaude API error: {error}\nContinue with: hive --dir "{workspace}"', file=sys.stderr)
            return 1

    print(f"\n{'DONE: checked and reviewed' if result.ok else 'NOT FINISHED'}  (about ${result.spent:.2f})")
    print(f"Folder: {workspace}\n\n{result.summary}")
    if not result.ok:
        print(f'\nWhat is wrong:\n{result.problems}\n\nContinue with: hive --dir "{workspace}"')
    return 0 if result.ok else 1
