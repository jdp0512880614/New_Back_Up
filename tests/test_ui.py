"""The control room's server, including a whole run started and steered from it."""

import json
import threading
import time
import urllib.error
import urllib.request

import pytest
from fake_api import FakeClaude, call, say

from hive import ui


class Room:
    def __init__(self, root):
        self.runs = ui.Runs(root)
        self.server = ui.listen(0, ui.control_handler(self.runs, "secret"))
        self.url = ui.origin(self.server)

    def ask(self, path, body=None, token="secret", url=None, **headers):
        data = None if body is None else json.dumps(body).encode()
        if data is not None and token:
            headers["X-Hive-Token"] = token
        request = urllib.request.Request((url or self.url) + path, data, headers)
        try:
            with urllib.request.urlopen(request, timeout=10) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()

    def json(self, path, body=None):
        status, data = self.ask(path, body)
        assert status == 200, data
        return json.loads(data)

    def until(self, run, wanted):
        """Follow a run's log until an event matches."""
        events, after, deadline = [], 0, time.monotonic() + 30
        while time.monotonic() < deadline:
            data = self.json(f"/api/runs/{run}/events?after={after}")
            events, after = events + data["events"], data["next"]
            if any(wanted(e) for e in events):
                return events
            time.sleep(0.05)
        raise AssertionError(f"never happened; saw {events}")


@pytest.fixture
def room(tmp_path):
    room = Room(tmp_path / "builds")
    yield room
    for process in room.runs.processes.values():
        process.kill()
        process.wait()
    for server in [room.server, *room.runs.previews.values()]:
        server.shutdown()
        server.server_close()


@pytest.fixture
def claude(monkeypatch):
    fakes = []

    def start(script):
        fakes.append(FakeClaude(script))
        monkeypatch.setenv("ANTHROPIC_BASE_URL", fakes[-1].url)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
        return fakes[-1]

    yield start
    for fake in fakes:
        fake.close()


def old_build(room, name="old"):
    folder = room.runs.root / name
    (folder / ".hive").mkdir(parents=True)
    (folder / ".hive" / "log.jsonl").write_text('{"kind": "end", "ok": true}\n{"half')
    (folder / "index.html").write_text("<p>built</p>")
    return folder


def test_build_from_the_page(room, claude):
    claude({
        "lead": [[call("write_file", path="site/index.html", content="hi")],
                 [call("finish", summary="Built it.", check_command="exit 0")]],
        "reviewer": [[call("verdict", passed=True)]],
    })
    run = room.json("/api/runs", {"request": "a page", "budget": 3})["id"]
    events = room.until(run, lambda e: e["kind"] == "end")
    assert events[0]["kind"] == "start" and events[0]["budget"] == 3
    assert events[-1]["ok"] and events[-1]["text"] == "Built it."
    room.runs.processes[run].wait(10)
    listed = room.json("/api/runs")["runs"][0]
    assert (listed["status"], listed["request"]) == ("done", "a page")
    preview = room.json(f"/api/runs/{run}/preview", {})
    assert preview["pages"] == ["site/index.html"] and preview["origin"] != room.url
    assert room.ask("/site/", url=preview["origin"]) == (200, b"hi")


def test_message_then_stop(room, claude):
    waiting = [call("run_command", command="sleep 0.3")]
    fake = claude({"lead": [waiting] * 200})
    run = room.json("/api/runs", {"request": "a page"})["id"]
    room.until(run, lambda e: e["kind"] == "tool")
    room.json(f"/api/runs/{run}/message", {"text": "make it blue"})
    room.until(run, lambda e: e["kind"] == "mail" and "blue" in e["text"])
    seen = time.monotonic() + 10
    while "make it blue" not in json.dumps(fake.requests[-1][1]) and time.monotonic() < seen:
        time.sleep(0.05)
    assert "make it blue" in json.dumps(fake.requests[-1][1])
    assert room.ask("/api/runs", {"run": run})[0] == 409
    room.json(f"/api/runs/{run}/stop", {})
    end = room.until(run, lambda e: e["kind"] == "end")[-1]
    assert not end["ok"] and "you stopped it" in end["problems"]


def test_other_websites_cannot_use_it(room):
    old_build(room)
    for token in (None, "wrong"):
        assert room.ask("/api/runs", {"request": "x"}, token=token)[0] == 403
    assert room.ask("/", Host="evil.example")[0] == 403
    assert room.ask("/api/runs", {"request": "x"}, Host="evil.example")[0] == 403
    origin = room.json("/api/runs/old/preview", {})["origin"]
    assert room.ask("/", url=origin, Host="evil.example")[0] == 403
    assert not room.runs.processes


def test_paths_stay_inside_the_build(room):
    old_build(room)
    (room.runs.root.parent / "private.txt").write_text("private")
    origin = room.json("/api/runs/old/preview", {})["origin"]
    for path in ("/../../private.txt", "/%2e%2e/%2e%2e/private.txt", "/.hive/log.jsonl", "/%2ehive/log.jsonl"):
        status, body = room.ask(path, url=origin)
        assert status in (400, 404) and b"private\n" not in body
    assert room.ask("/api/runs/old/file?path=../../private.txt")[0] == 400
    for run in ("..", ".", "%2e%2e", "old%2f..%2fold", "missing"):
        assert room.ask(f"/api/runs/{run}/files")[0] == 404


@pytest.mark.parametrize("options", [
    {"request": " "}, {"request": "x", "budget": -1}, {"request": "x", "budget": "nan"},
    {"request": "x", "effort": "--file"}, {"request": "x", "worker_model": "--dir"},
])
def test_bad_options(room, options):
    assert room.ask("/api/runs", options)[0] == 400
    assert not list(room.runs.root.iterdir())


def test_half_written_line_waits(room):
    folder = old_build(room)
    data = room.json("/api/runs/old/events")
    assert [e["kind"] for e in data["events"]] == ["end"] and not data["more"]
    with (folder / ".hive" / "log.jsonl").open("a") as f:
        f.write('": 1}\n')
    assert room.json(f"/api/runs/old/events?after={data['next']}")["events"] == [{"half": 1}]
