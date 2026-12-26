"""The team: hiring, messaging, the budget, and the checks before work counts as done."""

from __future__ import annotations

import asyncio
import base64
import json
import platform
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

from anthropic import AsyncAnthropic, beta_async_tool

from hive import prompts
from hive.agent import Agent, AgentStopped
from hive.budget import Budget, BudgetExceeded
from hive.eyes import Eyes, picture
from hive.files import Files
from hive.shell import SHELL_NAME, Shell

MAX_NUDGES = 3
POLL_SECONDS = 0.5
# A request may be at most 32 MB, and everything an agent has seen is sent again each time.
MEDIA_LIMIT = 16_000_000
PAGE_TYPES = (".html", ".htm", ".svg")
tool = beta_async_tool(eager_input_streaming=True)


@dataclass
class Options:
    model: str = "claude-opus-5-6"
    worker_model: str | None = None
    effort: str = "medium"
    budget: float = 10.0
    max_teammates: int = 6
    max_reviews: int = 3
    pass_env: tuple[str, ...] = ()


@dataclass
class Result:
    ok: bool
    summary: str
    problems: str = ""
    spent: float = 0.0


@dataclass
class Verdict:
    passed: bool | None = None
    problems: str = ""


@dataclass
class Team:
    workspace: Path
    client: AsyncAnthropic
    options: Options = field(default_factory=Options)
    show: object = print

    def __post_init__(self):
        self.workspace = self.workspace.resolve()
        self.state = self.workspace / ".hive"
        self.state.mkdir(parents=True, exist_ok=True)
        self.budget = Budget(self.options.budget)
        self.shell = Shell(self.workspace, self.state, self.options.pass_env)
        self.eyes = Eyes()
        self.shots = len(list(self.state.glob("shot-*.jpg")))
        self.agents: dict[str, Agent] = {}
        self.tasks: list[asyncio.Task] = []
        self.result: asyncio.Future | None = None
        self.reviews = 0
        self.warned = False
        self.request = ""

    # --- logging ---

    def log(self, kind: str, who: str, text: str, **extra) -> None:
        with (self.state / "log.jsonl").open("a", encoding="utf-8") as f:
            f.write(json.dumps({"time": time.time(), "kind": kind, "who": who, "text": text,
                                "spent": round(self.budget.spent, 4), **extra}) + "\n")
        if kind in ("start", "end", "mail", "working", "idle", "shot"):
            return  # for the control room, not the terminal
        if kind == "result" and not extra.get("failed"):
            return
        if kind == "tool":
            detail = next((str(v) for k, v in extra["input"].items() if k in ("command", "path", "page", "to", "name")), "")
            text = f"{text} {detail}"
        line = " ".join(text.split())
        line = line if len(line) <= 160 else line[:157] + "..."
        self.show(f"${self.budget.spent:6.2f}  {who:<12} {kind:<8} {line}")

    # --- tools ---

    def _work_tools(self, name: str, write: bool = True) -> list:
        files, shell = Files(self.workspace), self.shell
        shown = 0

        def show(text: str, data: bytes, kind: str = "image") -> list:
            nonlocal shown
            if shown + len(data) > MEDIA_LIMIT:
                raise ValueError("you have looked at as many pictures and PDFs as one conversation can hold. "
                                 "Check with a script instead.")
            shown += len(data)
            if kind == "image":
                self.shots += 1
                shot = f"shot-{self.shots}.jpg"
                (self.state / shot).write_bytes(data)
                self.log("shot", name, shot)
                return [{"type": "text", "text": text}, picture(data)]
            source = {"type": "base64", "media_type": "application/pdf", "data": base64.b64encode(data).decode()}
            return [{"type": "text", "text": text}, {"type": "document", "source": source}]

        @tool
        async def look_at_page(
            page: str, width: int = 1280, height: int = 800, dark: bool = False, full_page: bool = False,
            steps: list[str] = [],
        ) -> list:
            """Open a web page in a real browser, use it, and see it. Also reports script errors and sideways scrolling.

            Args:
                page: An HTML or SVG file in the workspace, or an http address such as a server you started.
                width: Window width. Use 390 for a phone.
                height: Window height.
                dark: Ask the page for its dark theme.
                full_page: Show the page down to 1600px instead of one window.
                steps: Done in order before the picture is taken, each starting from a fresh page. Forms:
                    "click SELECTOR", "fill SELECTOR => TEXT", "press Enter", "hover SELECTOR",
                    "scroll SELECTOR", "scroll 900", "wait 500". Selectors are CSS, or text=Save.
            """
            url = page
            if not re.match(r"https?://", page, re.I):
                full = files.resolve(page)
                if full.suffix.lower() not in PAGE_TYPES or not full.is_file():
                    raise ValueError(f"{page} is not an HTML or SVG file in the workspace, or an http address")
                url = full.as_uri()
            return show(*await self.eyes.look(url, width, height, dark, full_page, steps))

        @tool
        async def view_file(path: str) -> list:
            """See an image or PDF file.

            Args:
                path: File, relative to the workspace.
            """
            data = files.resolve(path).read_bytes()
            if data.startswith(b"%PDF-"):
                return show(path, data, "pdf")
            return show(path, await self.eyes.image(data))

        @tool
        async def run_command(command: str, timeout: int = 120, background: bool = False) -> str:
            """Run a shell command in the workspace and return its exit code and output.

            Args:
                command: The command to run.
                timeout: Seconds to allow, up to 1800. Raise it for installs, builds and long test runs.
                background: Leave it running and return at once, for servers. Its output goes to a log file.
            """
            if background:
                pid, log = await shell.start(command)
                return f"started, pid {pid}, output in {log.relative_to(self.workspace).as_posix()}"
            code, output = await shell.run(command, max(1, min(timeout, 1800)))
            status = "timed out and was killed" if code is None else f"exit code {code}"
            return f"[{status}]\n{output}"

        @tool
        async def list_files(path: str = ".") -> str:
            """List files under a folder, leaving out dependency and cache folders.

            Args:
                path: Folder, relative to the workspace.
            """
            return files.list(path)

        @tool
        async def read_file(path: str, offset: int = 1, limit: int = 2000) -> str:
            """Read a text file.

            Args:
                path: File, relative to the workspace.
                offset: First line to return, counting from 1.
                limit: How many lines to return.
            """
            return files.read(path, offset, limit)

        @tool
        async def write_file(path: str, content: str) -> str:
            """Create a file, or replace one whose current version you have read. Prefer edit_file for small changes.

            Args:
                path: File, relative to the workspace.
                content: The full contents.
            """
            return files.write(path, content)

        @tool
        async def edit_file(path: str, old: str, new: str) -> str:
            """Replace one exact piece of text in a file.

            Args:
                path: File, relative to the workspace.
                old: Text to replace. It must appear exactly once.
                new: Replacement text.
            """
            return files.edit(path, old, new)

        reading = [run_command, list_files, read_file, look_at_page, view_file]
        return [*reading, write_file, edit_file] if write else reading

    def _message_tool(self, sender: str):
        @tool
        async def send_message(to: str, text: str) -> str:
            """Send a message to an agent on the team. It arrives while they work, or wakes them if idle.

            Args:
                to: The agent's name, or "all" for everyone else.
                text: The message.
            """
            others = [name for name in self.agents if name != sender]
            targets = others if to == "all" else [to]
            if not targets or not set(targets) <= set(others):
                raise ValueError(f"no agent named {to}. You can message: {', '.join(others) or 'nobody yet'}")
            for name in targets:
                self.agents[name].deliver(sender, text)
            return f"sent to {', '.join(targets)}"

        return send_message

    def _lead_tools(self) -> list:
        @tool
        async def hire(name: str, role: str, brief: str) -> str:
            """Add a teammate, who starts work at once alongside everyone else.

            Args:
                name: Short lowercase name, such as "backend".
                role: What they specialise in.
                brief: The whole job: goal, files they own, interfaces, and how to prove it works.
            """
            if not re.fullmatch(r"[a-z][a-z0-9_-]{0,19}", name) or name in (*self.agents, "all", "reviewer", "system", "user"):
                raise ValueError("the name must be new, lowercase, and at most 20 letters, digits, - or _")
            if len(self.agents) > self.options.max_teammates:
                raise ValueError(f"the team is full ({self.options.max_teammates}). Message an idle teammate instead.")
            self._add_teammate(name, role)
            self.agents[name].deliver("lead", brief)
            return f"{name} has started"

        @tool
        async def finish(summary: str, check_command: str) -> str:
            """Submit the finished work. Stops background processes, runs the check, then has it reviewed.

            Args:
                summary: For the person who asked: what was built, how to run it, choices made, known limits.
                check_command: Command that proves it works, such as the test suite. It must exit with code 0.
            """
            return await self._finish(summary, check_command)

        return [*self._work_tools("lead"), self._message_tool("lead"), hire, finish]

    # --- people ---

    def _agent(self, name: str, system: str, tools: list, model: str, role: str = "") -> Agent:
        system = system.format(
            name=name, role=role, platform=f"{platform.system()} {platform.release()}", shell=SHELL_NAME
        )
        return Agent(name, system, tools, self.client, model, self.options.effort, self.budget, self._agent_log)

    def _agent_log(self, kind: str, who: str, text: str, **extra) -> None:
        self.log(kind, who, text, **extra)
        if not self.warned and self.budget.spent >= 0.8 * self.budget.limit and "lead" in self.agents:
            self.warned = True
            self.agents["lead"].deliver(
                "system", "80% of the budget is spent and the run stops dead at 100%. Drop extras and finish soon."
            )

    def _add_teammate(self, name: str, role: str) -> None:
        @tool
        async def wait_for_message(timeout: int = 300) -> str:
            """Pause until a message arrives.

            Args:
                timeout: Seconds to wait, up to 600.
            """
            try:
                await asyncio.wait_for(agent.mail.wait(), max(1, min(timeout, 600)))
            except asyncio.TimeoutError:
                return "nothing arrived"
            return "message received"

        tools = [*self._work_tools(name), self._message_tool(name), wait_for_message]
        model = self.options.worker_model or self.options.model
        agent = self._agent(name, prompts.TEAMMATE, tools, model, role)
        self.agents[name] = agent
        self.tasks.append(asyncio.create_task(self._run_teammate(agent)))

    async def _run_teammate(self, agent: Agent) -> None:
        lead = self.agents["lead"]

        async def report(said: str) -> None:
            lead.deliver(agent.name, said or "(ended its turn without a report)")

        while True:
            try:
                await agent.serve(report)
            except BudgetExceeded as error:
                if not self.result.done():
                    self.result.set_exception(error)
                return
            except AgentStopped as error:
                lead.deliver("system", f"{agent.name} stopped without finishing: {error}. You can message it to retry.")
            except Exception as error:
                self.log("crash", agent.name, f"{type(error).__name__}: {error}")
                self.agents.pop(agent.name, None)
                lead.deliver("system", f"{agent.name} crashed and is gone: {type(error).__name__}: {error}")
                return

    async def _run_lead(self) -> None:
        lead = self.agents["lead"]
        nudges = 0
        while not self.result.done():
            if not lead.inbox and not any(a.busy or a.inbox for a in self.agents.values() if a is not lead):
                nudges += 1
                if nudges > MAX_NUDGES:
                    raise AgentStopped("the lead kept ending its turn without finishing")
                lead.deliver("system", "Nobody is working and the job is not finished. Continue, or call `finish`.")
            else:
                nudges = 0
            await lead.mail.wait()
            await lead.turn(lead.take_mail(), stop=self.result.done)

    # --- finishing ---

    async def _finish(self, summary: str, check_command: str) -> str:
        working = [a.name for a in self.agents.values() if a.name != "lead" and (a.busy or a.inbox)]
        if working:
            raise ValueError(f"still working: {', '.join(working)}. Wait for their reports first.")
        await self.shell.stop_background()
        code, output = await self.shell.run(check_command, 1800)
        if code != 0:
            status = "timed out" if code is None else f"failed with exit code {code}"
            raise ValueError(f"the check {status}:\n{output}")

        self.reviews += 1
        verdict = await self._review(summary, check_command)
        await self.shell.stop_background()
        if verdict.passed:
            self.result.set_result(Result(True, summary))
            return "Approved. The job is done."
        if self.reviews >= self.options.max_reviews:
            self.result.set_result(Result(False, summary, verdict.problems))
            return "Not approved, and no reviews are left. The job ends here."
        left = self.options.max_reviews - self.reviews
        raise ValueError(f"the reviewer rejected it ({left} reviews left):\n{verdict.problems}")

    async def _review(self, summary: str, check_command: str) -> Verdict:
        result = Verdict()

        @tool
        async def verdict(passed: bool, problems: str = "") -> str:
            """Give your decision.

            Args:
                passed: Whether it delivers what was asked for.
                problems: If it fails, each problem and how to reproduce it.
            """
            if not passed and not problems.strip():
                raise ValueError("list the problems")
            result.passed, result.problems = passed, problems
            return "recorded"

        reviewer = self._agent(
            "reviewer", prompts.REVIEWER, [*self._work_tools("reviewer", write=False), verdict], self.options.model
        )
        text = (
            f"The request:\n<request>\n{self.request}\n</request>\n\n"
            f"The team's summary, to be checked rather than believed:\n<summary>\n{summary}\n</summary>\n\n"
            f"This check already passed: {check_command}"
        )
        try:
            for _ in range(3):
                await reviewer.turn(text, stop=lambda: result.passed is not None)
                if result.passed is not None:
                    return result
                text = "Call `verdict` with your decision."
        except AgentStopped as error:
            return Verdict(False, f"The review could not be completed: {error}")
        return Verdict(False, "The reviewer never gave a decision.")

    async def _watch(self) -> None:
        """Show that the run is alive, and pick up what the control room leaves in the state folder."""
        alive, stop, inbox = self.state / "alive", self.state / "stop", self.state / "inbox"
        while True:
            try:
                alive.touch()
                self.shell.stop_floods()
            except OSError:  # Windows: a virus scanner can hold a file for a moment
                pass
            if stop.exists():
                raise AgentStopped("you stopped it")
            for note in sorted(inbox.glob("*.txt")):
                try:
                    text = note.read_text(encoding="utf-8")
                    note.unlink()
                except OSError:
                    continue  # still held; next time round
                self.request += f"\n\n[Added while the team was working]\n{text}"
                self.agents["lead"].deliver("user", text)
            await asyncio.sleep(POLL_SECONDS)

    async def run(self, request: str) -> Result:
        (self.state / "stop").unlink(missing_ok=True)
        self.log("start", "user", request, budget=self.budget.limit, model=self.options.model)
        try:
            result = await self._run(request)
        except BaseException as error:
            stopped = isinstance(error, (asyncio.CancelledError, KeyboardInterrupt))
            self.log("end", "user", "The run stopped before the work was finished.", ok=False,
                     problems="you stopped it" if stopped else f"{type(error).__name__}: {error}")
            raise
        finally:
            for name in ("alive", "stop"):
                (self.state / name).unlink(missing_ok=True)
        self.log("end", "user", result.summary, ok=result.ok, problems=result.problems)
        return result

    async def _run(self, request: str) -> Result:
        self.request = request
        self.result = asyncio.get_running_loop().create_future()
        lead = self._agent("lead", prompts.LEAD, self._lead_tools(), self.options.model)
        self.agents["lead"] = lead
        existing = Files(self.workspace).list()
        start = f"Build this:\n<request>\n{request}\n</request>"
        if existing != "(no files)":
            start += "\n\nThe workspace already has files, maybe from an earlier unfinished run. Look before you build."
        lead.deliver("user", start)

        lead_task = asyncio.create_task(self._run_lead())
        watch_task = asyncio.create_task(self._watch())
        self.tasks += [lead_task, watch_task]
        try:
            await asyncio.wait({lead_task, watch_task, self.result}, return_when=asyncio.FIRST_COMPLETED)
            if not self.result.done():
                (lead_task if lead_task.done() else watch_task).result()  # raises what stopped the run
            result = self.result.result()
        except (BudgetExceeded, AgentStopped) as error:
            result = Result(False, "The run stopped before the work was finished.", str(error))
        finally:
            for task in self.tasks:
                task.cancel()
            await asyncio.gather(*self.tasks, return_exceptions=True)
            await self.shell.stop_background()
            await self.eyes.close()
        result.spent = self.budget.spent
        return result
