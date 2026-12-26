"""Agents looking at pages, images and PDFs, and what happens when that goes wrong."""

import base64
import json
import shutil
from pathlib import Path

import pytest
from fake_api import FakeClaude, call

from hive.cli import main

PIXEL = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
PAGE = """<!doctype html><title>Tips</title><meta name=viewport content="width=device-width">
<input id=bill><button onclick="out.textContent='Tip '+bill.value*.2">Work it out</button><p id=out></p>
<div style="width:900px">wide</div><script>console.error('boom'); if (innerWidth > 600) alert('hi')</script>"""


@pytest.fixture(autouse=True)
def browser(monkeypatch):
    for path in ("/opt/pw-browsers/chromium", *map(shutil.which, ("chromium", "google-chrome", "msedge"))):
        if path and Path(path).exists():
            return monkeypatch.setenv("HIVE_BROWSER", path)


@pytest.fixture
def run_team(tmp_path, monkeypatch):
    fakes = []

    def run(script, files={}):
        folder = tmp_path / "out"
        folder.mkdir()
        for name, data in files.items():
            (folder / name).write_bytes(data)
        fakes.append(FakeClaude(script))
        monkeypatch.setenv("ANTHROPIC_BASE_URL", fakes[-1].url)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
        return fakes[-1], main(["make a page", "--dir", str(folder)])

    yield run
    for fake in fakes:
        fake.close()


def results(fake, who="lead"):
    """Every tool result the model was sent, as (text, kinds of block)."""
    found = {}
    for name, body in fake.requests:
        for message in body["messages"] if name == who else []:
            for block in message["content"] if isinstance(message["content"], list) else []:
                if block.get("type") == "tool_result":
                    content = block["content"]
                    content = [{"type": "text", "text": content}] if isinstance(content, str) else content
                    found[block["tool_use_id"]] = (" ".join(b.get("text", "") for b in content), [b["type"] for b in content])
    return list(found.values())


FINISH = [call("finish", summary="Done.", check_command="exit 0")]
PASS = {"reviewer": [[call("verdict", passed=True)]]}


def test_uses_a_page_and_sees_it(run_team, tmp_path):
    fake, _ = run_team({"lead": [
        [call("write_file", path="index.html", content=PAGE)],
        [call("look_at_page", page="index.html", width=390, steps=["fill #bill => 50", "click text=Work it out"])],
        [call("look_at_page", page="index.html", steps=["click #missing-thing"])],
        [call("look_at_page", page="index.html", steps=["dance"])],
        [call("look_at_page", page="../outside.html")],
        FINISH], **PASS})
    seen = results(fake)
    assert seen[1][1] == ["text", "image"]
    assert "console error: boom" in seen[1][0] and "scrolls sideways" in seen[1][0]
    assert "step 'click #missing-thing'" in seen[2][0]
    assert "cannot understand step 'dance'" in seen[3][0]
    assert "Error" in seen[4][0] and seen[4][1] == ["text"]
    assert len(list(tmp_path.rglob("shot-*.jpg"))) == 1


def test_views_images_and_pdfs_and_refuses_the_rest(run_team, tmp_path):
    fake, _ = run_team({"lead": [
        [call("view_file", path="dot.png"), call("view_file", path="a.pdf"), call("view_file", path="broken.png"),
         call("read_file", path="dot.png")],
        FINISH], **PASS}, files={"dot.png": PIXEL, "a.pdf": b"%PDF-1.4 x", "broken.png": b"not a picture"})
    seen = results(fake)
    assert [kinds for _, kinds in seen[:2]] == [["text", "image"], ["text", "document"]]
    assert "not an image" in seen[2][0] and "use view_file" in seen[3][0]


def test_rejected_picture_does_not_end_the_run(run_team):
    refusal = {"status": 400, "message": "Could not process image"}
    fake, code = run_team({"lead": [[call("view_file", path="dot.png")], refusal, FINISH], **PASS}, files={"dot.png": PIXEL})
    assert code == 0
    text, kinds = results(fake)[0]
    assert "could not accept" in text and "image" not in kinds


def test_a_frozen_page_does_not_freeze_the_run(run_team, monkeypatch):
    monkeypatch.setattr("hive.eyes.LOOK_SECONDS", 4)
    fake, code = run_team({
        "lead": [[call("look_at_page", page="stuck.html")], [call("look_at_page", page="fine.html")],
                 [call("finish", summary="ok", check_command="exit 0")]],
        "reviewer": [[call("verdict", passed=True)]],
    }, {"stuck.html": b"<script>setTimeout(() => { while (true); }, 100)</script>", "fine.html": b"<title>Fine</title>"})
    said = json.dumps(fake.seen("lead")[-1]["messages"])
    assert code == 0 and "the page froze" in said and "title: Fine" in said
