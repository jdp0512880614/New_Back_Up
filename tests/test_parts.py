import asyncio
import sys
import time
from types import SimpleNamespace

import pytest

from hive.budget import Budget
from hive.files import Files
from hive.shell import Shell

PY = f'"{sys.executable}"' if sys.platform != "win32" else f'& "{sys.executable}"'


def test_no_overwriting_a_teammates_change(tmp_path):
    a, b = Files(tmp_path), Files(tmp_path)
    a.write("f.txt", "one")
    a.write("f.txt", "two")
    with pytest.raises(ValueError, match="Read it first"):
        b.write("f.txt", "three")
    b.read("f.txt")
    b.write("f.txt", "three")
    with pytest.raises(ValueError, match="Read it first"):
        a.write("f.txt", "four")
    a.edit("f.txt", "three", "3")
    assert (tmp_path / "f.txt").read_text() == "3"
    with pytest.raises(ValueError, match="Read it first"):
        a.write("f.txt", "four")


def test_edit_needs_one_match(tmp_path):
    files = Files(tmp_path)
    files.write("f", "aa")
    for old in ("a", "b", ""):
        with pytest.raises(ValueError, match="exactly once"):
            files.edit("f", old, "x")


def test_framework_folder_and_outside_links_are_off_limits(tmp_path):
    root = tmp_path / "w"
    root.mkdir()
    files = Files(root)
    with pytest.raises(ValueError):
        files.write(".hive/log.jsonl", "")
    with pytest.raises(ValueError):
        files.read(str(tmp_path / "secret"))
    if sys.platform != "win32":
        (root / "link").symlink_to(tmp_path)
        with pytest.raises(ValueError):
            files.read("link/secret")


def test_shell_hides_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-hidden")
    monkeypatch.setenv("MY_TOKEN", "allowed")
    command = f"{PY} -c \"import os; print(os.getenv('ANTHROPIC_API_KEY'), os.getenv('MY_TOKEN'))\""
    assert asyncio.run(Shell(tmp_path, tmp_path).run(command))[1].split() == ["None", "None"]
    assert asyncio.run(Shell(tmp_path, tmp_path, ("MY_TOKEN",)).run(command))[1].split() == ["None", "allowed"]


def test_missing_program_fails(tmp_path):
    assert asyncio.run(Shell(tmp_path, tmp_path).run("no-such-program-here"))[0] not in (0, None)


def test_timeout_kills_the_command(tmp_path):
    began = time.monotonic()
    code, _ = asyncio.run(Shell(tmp_path, tmp_path).run(f'{PY} -c "import time; time.sleep(60)"', timeout=1))
    assert code is None and time.monotonic() - began < 15


def test_long_output_is_clipped(tmp_path):
    _, out = asyncio.run(Shell(tmp_path, tmp_path).run(f"{PY} -c \"print('a' + 'x' * 90000 + 'z')\""))
    assert len(out) < 21_000 and out.startswith("a") and out.strip().endswith("z")


def test_background_process_is_stopped(tmp_path):
    script = "import time\nwhile True:\n    open('beat', 'a').write('x'); time.sleep(0.05)\n"
    (tmp_path / "beat.py").write_text(script)

    async def go():
        shell = Shell(tmp_path, tmp_path)
        await shell.start(f"{PY} beat.py")
        for _ in range(200):
            if (tmp_path / "beat").exists():
                break
            await asyncio.sleep(0.05)
        await shell.stop_background()
        size = (tmp_path / "beat").stat().st_size
        await asyncio.sleep(0.4)
        assert size and (tmp_path / "beat").stat().st_size == size

    asyncio.run(go())


def test_budget_counts_every_pass():
    def part(**kw):
        zero = dict.fromkeys(("input_tokens", "output_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"), 0)
        return SimpleNamespace(**{**zero, "iterations": None, "server_tool_use": None, **kw})

    budget = Budget(100)
    budget.record("claude-opus-5-6", part(input_tokens=1_000_000, cache_read_input_tokens=1_000_000))
    assert budget.spent == pytest.approx(4.20)
    summary, main = part(output_tokens=1_000_000), part(input_tokens=1_000_000)
    budget.record("claude-opus-5-6", part(input_tokens=1_000_000, iterations=[summary, main]))
    assert budget.spent == pytest.approx(28.20)


def test_a_command_stuck_printing_is_killed(tmp_path, monkeypatch):
    monkeypatch.setattr("hive.shell.FLOOD_BYTES", 1_000_000)
    (tmp_path / "flood.py").write_text("while True: print('x' * 1000)")

    async def go():
        shell = Shell(tmp_path, tmp_path)
        code, out = await shell.run(f"{PY} flood.py", timeout=30)
        _, log = await shell.start(f"{PY} flood.py")
        while shell.background:
            await asyncio.sleep(0.1)
            shell.stop_floods()
        return code, out, log

    code, out, log = asyncio.run(asyncio.wait_for(go(), 40))
    assert code and "[killed" in out
    assert log.stat().st_size < 100_000 and "[killed" in log.read_text()
