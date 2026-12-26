"""One agent: a conversation with Claude, an inbox, and the loop that runs its tools."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable

import anthropic
import httpx2
from anthropic import AsyncAnthropic

from hive.budget import Budget, BudgetExceeded

MAX_TOKENS = 128_000
MAX_ATTEMPTS = 5
OUTAGE_SECONDS = 1800  # how long to wait for the API, or the internet, to come back


class AgentStopped(Exception):
    """The model ended in a way the agent cannot continue from."""


def retryable(error: Exception) -> bool:
    """The SDK retries failed requests, but not a stream that breaks part-way."""
    if isinstance(error, anthropic.APIStatusError):
        # An error event inside a stream carries the stream's own 200 status.
        return error.status_code in (200, 408, 409, 429) or error.status_code >= 500
    if isinstance(error, (anthropic.APIConnectionError, httpx2.TransportError)):
        return True
    # Tool input that is not valid JSON.
    return isinstance(error, ValueError) and not isinstance(error, anthropic.AnthropicError)


def outage(error: Exception) -> bool:
    """The API is busy or out of reach. Waiting costs nothing, so be patient."""
    if isinstance(error, anthropic.APIStatusError):
        return error.status_code in (200, 429) or error.status_code >= 500
    return isinstance(error, (anthropic.APIConnectionError, httpx2.TransportError))


def encodable(value):
    """Replace half characters, as in some odd file names, which cannot be sent."""
    if isinstance(value, str):
        return value.encode("utf-8", "replace").decode("utf-8")
    if isinstance(value, dict):
        return {k: encodable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [encodable(v) for v in value]
    return encodable(value.to_dict()) if hasattr(value, "to_dict") else value


class Agent:
    def __init__(
        self,
        name: str,
        system: str,
        tools: list,
        client: AsyncAnthropic,
        model: str,
        effort: str,
        budget: Budget,
        log: Callable[..., None],
    ):
        self.name = name
        self.model = model
        self.budget = budget
        self.log = log
        self.client = client
        self.tools = {tool.name: tool for tool in tools}
        self.messages: list = []
        self.inbox: list[str] = []
        self.mail = asyncio.Event()
        self.busy = False
        self.container: str | None = None
        self.request = {
            "model": model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "tools": [t.to_dict() for t in tools] + [
                {"type": "web_search_20260318", "name": "web_search"},
                {"type": "web_fetch_20260318", "name": "web_fetch"},
            ],
            "output_config": {"effort": effort},
            "cache_control": {"type": "ephemeral"},
            "context_management": {"edits": [{"type": "compact_20260112"}]},
            "betas": ["compact-2026-01-12"],
        }
        if "haiku" not in model:  # Haiku has no server-side fallback
            self.request["fallbacks"] = "default"
            self.request["betas"].append("server-side-fallback-2026-07-01")

    # --- mailbox ---

    def deliver(self, sender: str, text: str) -> None:
        self.log("mail", sender, text, to=self.name)
        self.inbox.append(f"[Message from {sender}]\n{text}")
        self.mail.set()

    def take_mail(self) -> str:
        text = "\n\n".join(self.inbox)
        self.inbox.clear()
        self.mail.clear()
        return text

    # --- conversation ---

    async def _ask(self):
        attempt, down_since = 0, None
        while True:
            attempt += 1
            self.budget.check()
            extra = {"container": self.container} if self.container else {}
            try:
                async with self.client.beta.messages.stream(
                    **self.request, **extra, messages=self.messages
                ) as stream:
                    response = await stream.get_final_message()
            except Exception as error:
                if self.container and isinstance(error, anthropic.BadRequestError) and "container" in str(error):
                    self.container = None  # web search's sandbox expired
                    continue
                if isinstance(error, anthropic.BadRequestError) and self._drop_media():
                    self.log("retry", self.name, f"the API rejected a picture or PDF: {error}")
                    continue
                if isinstance(error, UnicodeEncodeError) and attempt == 1:
                    self.messages[-2:] = encodable(self.messages[-2:])
                    continue
                down_since = down_since or time.monotonic()
                waited = time.monotonic() - down_since
                hopeless = waited > OUTAGE_SECONDS if outage(error) else attempt >= MAX_ATTEMPTS
                if hopeless or not retryable(error):
                    raise
                self.log("retry", self.name, f"{type(error).__name__}: {error}")
                await asyncio.sleep(min(2**attempt, 30))
                continue
            self.budget.record(self.model, response.usage)
            if response.container:
                self.container = response.container.id
            return response

    def _drop_media(self) -> bool:
        """Take pictures and PDFs out of the message just rejected, so one bad file cannot end the run.

        Only the newest message: the API has already accepted, and must keep seeing, the rest.
        """
        dropped = False
        for result in self.messages[-1]["content"] if isinstance(self.messages[-1]["content"], list) else []:
            if isinstance(result.get("content"), list):
                kept = [b for b in result["content"] if b["type"] == "text"]
                if len(kept) < len(result["content"]):
                    kept.append({"type": "text", "text": "[The API could not accept this picture or PDF, so it is left out.]"})
                    result["content"], dropped = kept, True
        return dropped

    async def _call(self, block) -> dict:
        self.log("tool", self.name, block.name, input=block.input, id=block.id)
        failed = False
        try:
            if block.name not in self.tools:
                raise ValueError(f"no tool named {block.name}")
            content = await self.tools[block.name].call(block.input)
        except (BudgetExceeded, AgentStopped, anthropic.AnthropicError):
            raise  # a nested review hit something that ends the whole run
        except Exception as error:
            content, failed = f"Error: {error or type(error).__name__}", True
        text = content if isinstance(content, str) else "\n".join(b["text"] for b in content if b["type"] == "text")
        self.log("result", self.name, text, tool=block.name, failed=failed, id=block.id)
        return {"type": "tool_result", "tool_use_id": block.id, "content": content, "is_error": failed}

    async def turn(self, text: str, stop: Callable[[], bool] = lambda: False) -> str:
        """Send text, run tools until the agent ends its turn, and return its closing words."""
        self.log("working", self.name, "")
        try:
            return await self._turn(text, stop)
        finally:
            self.log("idle", self.name, "")

    async def _turn(self, text: str, stop: Callable[[], bool]) -> str:
        self.messages.append({"role": "user", "content": text})
        while True:
            response = await self._ask()
            reason = response.stop_reason
            calls = [b for b in response.content if b.type == "tool_use"]
            said = "\n".join(b.text for b in response.content if b.type == "text").strip()
            if reason not in ("tool_use", "end_turn", "max_tokens", "pause_turn"):
                # Not added to the history, so the conversation stays valid.
                raise AgentStopped(f"the model stopped with '{reason}'")
            if response.content:
                self.messages.append({"role": "assistant", "content": response.content})
            if said:
                self.log("say", self.name, said)

            if reason == "end_turn":
                return said
            if reason == "pause_turn":
                continue
            if reason == "max_tokens":
                cut = "Your output was cut off at the length limit. Continue in smaller pieces."
                self.messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": b.id, "content": f"Not run. {cut}", "is_error": True}
                    for b in calls
                ] or cut})
                continue

            results = await asyncio.gather(*(self._call(b) for b in calls))
            if self.inbox:
                # Inside a tool result: a turn that also used web search accepts nothing else.
                note = "\n\n[Arrived while you were working]\n" + self.take_mail()
                last = results[-1]["content"]
                results[-1]["content"] = last + note if isinstance(last, str) else [*last, {"type": "text", "text": note}]
            self.messages.append({"role": "user", "content": results})
            if stop():
                return said

    async def serve(self, on_turn_end: Callable[[str], Awaitable[None]]) -> None:
        """Handle mail forever, reporting after each turn."""
        while True:
            await self.mail.wait()
            self.busy = True
            try:
                said = await self.turn(self.take_mail())
            finally:
                self.busy = bool(self.inbox)
            await on_turn_end(said)
