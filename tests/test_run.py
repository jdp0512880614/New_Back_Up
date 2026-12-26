"""Whole runs, through the command line and the real SDK, against a fake API."""

import json
import sys

import pytest
from fake_api import FakeClaude, call, say

from hive import agent as agent_module
from hive.cli import main

PY = f'"{sys.executable}"' if sys.platform != "win32" else f'& "{sys.executable}"'
PASS = [call("verdict", passed=True)]


@pytest.fixture
def hive(tmp_path, monkeypatch):
    fakes = []

    def run(script, *args, request="make a greeter"):
        fake = FakeClaude(script)
        fakes.append(fake)
        monkeypatch.setenv("ANTHROPIC_BASE_URL", fake.url)
        monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test")
        code = main([*([request] if request else []), "--dir", str(tmp_path / "out"), *args])
        return code, fake

    run.dir = tmp_path / "out"
    yield run
    for fake in fakes:
        fake.close()


def results(body):
    """Every tool result in a request, newest last."""
    return [b for m in body["messages"] if isinstance(m["content"], list)
            for b in m["content"] if b.get("type") == "tool_result"]


def finish(check=f"{PY} -c 0"):
    return [call("finish", summary="Built it.", check_command=check)]


def test_solo_build(hive, capsys):
    code, fake = hive({
        "lead": [[call("write_file", path="hi.py", content="print('hi')\n")], finish(f"{PY} hi.py")],
        "reviewer": [PASS],
    })
    assert code == 0
    assert (hive.dir / "hi.py").read_text() == "print('hi')\n"
    assert "DONE" in capsys.readouterr().out
    assert "make a greeter" in fake.seen("reviewer")[0]["messages"][0]["content"]
    assert "write_file" not in {t["name"] for t in fake.seen("reviewer")[0]["tools"]}


def test_teammates_message_each_other(hive):
    code, fake = hive({
        "lead": [
            [call("hire", name="api", role="API {dev}", brief="build the api"),
             call("hire", name="web", role="web dev", brief="build the page")],
            [say("waiting")],
            [say("waiting")],
            finish(),
        ],
        "api": [[call("send_message", to="web", text="the port is 8123")], [say("api done")]],
        "web": [[call("wait_for_message", timeout=20)], [say("web done")]],
        "reviewer": [PASS],
    })
    assert code == 0
    assert "API {dev}" in fake.seen("api")[0]["system"]
    got = results(fake.seen("web")[-1])[-1]["content"]
    assert "[Message from api]" in got and "the port is 8123" in got
    lead = json.dumps(fake.seen("lead")[-1]["messages"])
    assert "api done" in lead and "web done" in lead


def test_failed_check_and_rejection_go_back_to_the_lead(hive):
    code, fake = hive({
        "lead": [finish(f'{PY} -c "raise SystemExit(3)"'), finish(), finish()],
        "reviewer": [[call("verdict", passed=False, problems="the button is dead")], PASS],
    })
    assert code == 0
    back = [r for r in results(fake.seen("lead")[-1]) if r["is_error"]]
    assert "exit code 3" in back[0]["content"]
    assert "the button is dead" in back[1]["content"]
    assert len(fake.seen("reviewer")) == 2


def test_gives_up_honestly_after_three_rejections(hive, capsys):
    reject = [call("verdict", passed=False, problems="still broken")]
    code, _ = hive({"lead": [finish()] * 5, "reviewer": [reject] * 5})
    out = capsys.readouterr().out
    assert code == 1 and "NOT FINISHED" in out and "still broken" in out


def test_budget_stops_the_run(hive, capsys):
    looping = {"blocks": [call("list_files")], "output_tokens": 20_000}  # $0.40 each
    code, fake = hive({"lead": [looping] * 50}, "--budget", "1")
    assert code == 1 and "budget" in capsys.readouterr().out
    assert len(fake.requests) == 3
    assert "80% of the budget" in json.dumps(fake.requests[-1][1]["messages"])


def test_teammate_hitting_the_budget_stops_the_run(hive, capsys):
    looping = {"blocks": [call("list_files")], "output_tokens": 20_000}
    code, _ = hive({"lead": [[call("hire", name="a", role="r", brief="b")]], "a": [looping] * 50}, "--budget", "1")
    assert code == 1 and "budget" in capsys.readouterr().out


def test_lead_that_quits_early_is_nudged_then_stopped(hive):
    code, fake = hive({"lead": [[say("I think we're good")]] * 20})
    assert code == 1
    assert len(fake.requests) == 4


def test_cannot_finish_while_someone_works(hive):
    code, fake = hive({
        "lead": [[call("hire", name="a", role="r", brief="b")], finish(), [say("ok")], finish()],
        "a": [[call("run_command", command=f'{PY} -c "import time; time.sleep(2)"')], [say("done")]],
        "reviewer": [PASS],
    })
    assert code == 0
    assert "still working: a" in json.dumps(fake.seen("lead")[-1]["messages"])


def test_bad_tool_input_and_escape_are_reported_to_the_agent(hive):
    code, fake = hive({
        "lead": [
            [call("write_file", path="x"), call("write_file", path="../x", content=""), call("nope")],
            finish(),
        ],
        "reviewer": [PASS],
    })
    assert code == 0
    missing, outside, unknown = results(fake.seen("lead")[1])
    assert all(r["is_error"] for r in (missing, outside, unknown))
    assert "content" in missing["content"] and "outside" in outside["content"]
    assert not (hive.dir.parent / "x").exists()


def test_broken_stream_is_retried(hive, monkeypatch):
    real = agent_module.asyncio.sleep
    monkeypatch.setattr(agent_module.asyncio, "sleep", lambda _: real(0))
    code, fake = hive({"lead": [{"blocks": [say("x")], "break": True}, finish()], "reviewer": [PASS]})
    assert code == 0
    assert fake.seen("lead")[0]["messages"] == fake.seen("lead")[1]["messages"]


def test_long_outage_is_waited_out(hive, monkeypatch):
    real = agent_module.asyncio.sleep
    monkeypatch.setattr(agent_module.asyncio, "sleep", lambda _: real(0))
    broken = {"blocks": [say("x")], "break": True}
    code, _ = hive({"lead": [broken] * 12 + [finish()], "reviewer": [PASS]})
    assert code == 0


def test_text_that_cannot_be_sent_is_cleaned(hive, monkeypatch):
    monkeypatch.setattr("hive.team.Files.list", lambda *_: "odd \ud800 name")
    code, fake = hive({"lead": [[call("list_files")], finish()], "reviewer": [PASS]})
    assert code == 0 and results(fake.seen("lead")[1])[0]["content"] == "odd ? name"


def test_truncated_tool_call_is_not_run(hive):
    code, fake = hive({
        "lead": [{"blocks": [call("write_file", path="half.txt", content="ha")], "stop": "max_tokens"}, finish()],
        "reviewer": [PASS],
    })
    assert code == 0 and not (hive.dir / "half.txt").exists()
    assert "Not run" in results(fake.seen("lead")[1])[0]["content"]


def test_refusals(hive, capsys):
    refuse = {"blocks": [], "stop": "refusal"}
    code, fake = hive({
        "lead": [[call("hire", name="a", role="r", brief="b")], [say("wait")], finish()],
        "a": [refuse],
        "reviewer": [PASS],
    })
    assert code == 0
    assert "a stopped without finishing" in json.dumps(fake.seen("lead")[-1]["messages"])
    code, _ = hive({"lead": [refuse]})
    assert code == 1 and "refusal" in capsys.readouterr().out


def test_history_is_append_only(hive):
    _, fake = hive({"lead": [[call("list_files")], [call("list_files")], finish()], "reviewer": [PASS]})
    bodies = fake.seen("lead")
    for before, after in zip(bodies, bodies[1:]):
        assert after["messages"][: len(before["messages"])] == before["messages"]
        assert (after["system"], after["tools"]) == (before["system"], before["tools"])


def test_continue_reuses_the_request(hive):
    hive({"lead": [{"blocks": [], "stop": "refusal"}]}, request="make a clock")
    (hive.dir / "a.txt").write_text("x")
    code, fake = hive({"lead": [finish()], "reviewer": [PASS]}, request=None)
    first = fake.seen("lead")[0]["messages"][0]["content"]
    assert code == 0 and "make a clock" in first and "already has files" in first


def test_bad_key(hive, capsys):
    code, _ = hive({"lead": [{"status": 401, "message": "invalid x-api-key"}]})
    assert code == 2 and "ANTHROPIC_API_KEY" in capsys.readouterr().err


def test_a_later_request_adds_to_the_first(hive):
    hive({"lead": [{"blocks": [], "stop": "refusal"}]}, request="make a clock")
    _, fake = hive({"lead": [finish()], "reviewer": [PASS]}, request="Keep going.")
    for who in ("lead", "reviewer"):
        text = fake.seen(who)[0]["messages"][0]["content"]
        assert text.count("make a clock") == 1 and "Keep going." in text
    (hive.dir / ".hive" / "request.txt").write_text("Keep going.")  # as older versions left it
    _, fake = hive({"lead": [finish()], "reviewer": [PASS]}, request=None)
    assert "make a clock" in fake.seen("lead")[0]["messages"][0]["content"]
