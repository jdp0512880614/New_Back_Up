"""A local stand-in for the Claude API that streams scripted replies."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def say(text):
    return {"type": "text", "text": text}


def call(name, /, **args):
    return {"type": "tool_use", "name": name, "input": args}


class FakeClaude:
    """`script` maps an agent name to its replies: a list of blocks, or a dict to override more."""

    def __init__(self, script):
        self.script = {k: list(v) for k, v in script.items()}
        self.requests: list[tuple[str, dict]] = []
        self.lock = threading.Lock()
        fake = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["content-length"])))
                fake.reply(self, body)

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()

    def seen(self, who):
        return [body for name, body in self.requests if name == who]

    @staticmethod
    def who(system):
        if "You are an independent reviewer" in system:
            return "reviewer"
        return system.split('You are "')[1].split('"')[0]

    def reply(self, handler, body):
        who = self.who(body["system"])
        with self.lock:
            self.requests.append((who, body))
            n = len(self.requests)
            turn = self.script[who].pop(0) if self.script.get(who) else [say("nothing left to do")]
        turn = turn if isinstance(turn, dict) else {"blocks": turn}
        if "status" in turn:
            data = json.dumps({"type": "error", "error": {"type": "error", "message": turn["message"]}}).encode()
            handler.send_response(turn["status"])
            handler.send_header("content-type", "application/json")
            handler.send_header("content-length", str(len(data)))
            handler.end_headers()
            handler.wfile.write(data)
            return

        blocks = turn["blocks"]
        stop = turn.get("stop") or ("tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn")
        usage = {"input_tokens": 1000, "output_tokens": 0, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 0}
        events = [{"type": "message_start", "message": {
            "id": f"msg_{n}", "type": "message", "role": "assistant", "model": body["model"], "content": [],
            "stop_reason": None, "stop_sequence": None, "usage": usage}}]
        for i, block in enumerate(blocks):
            if block["type"] == "text":
                start, delta = {"type": "text", "text": ""}, {"type": "text_delta", "text": block["text"]}
            else:
                start = {"type": "tool_use", "id": f"toolu_{n}_{i}", "name": block["name"], "input": {}}
                delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
            events += [
                {"type": "content_block_start", "index": i, "content_block": start},
                {"type": "content_block_delta", "index": i, "delta": delta},
                {"type": "content_block_stop", "index": i},
            ]
        if turn.get("break"):
            events = events[:2] + [{"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}]
        else:
            events += [
                {"type": "message_delta", "delta": {"stop_reason": stop, "stop_sequence": None},
                 "usage": {**usage, "output_tokens": turn.get("output_tokens", 100)}},
                {"type": "message_stop"},
            ]
        handler.send_response(200)
        handler.send_header("content-type", "text/event-stream")
        handler.end_headers()
        for event in events:
            handler.wfile.write(f"event: {event['type']}\ndata: {json.dumps(event)}\n\n".encode())
