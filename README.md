# hive

Tell it what to build. A team of Claude agents designs it, splits up the work, talks to each other,
builds it, tests it, and has it reviewed before calling it done. It never stops to ask you anything.

## Windows

Needs Python 3.10+. Setup makes a `.venv` here and asks for your Claude API key once.

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1
.\hive.cmd "a web app that tracks my truck maintenance, with reminders and a CSV export"
```

### The control room

Double-click `Control Room.cmd`, or run `.\hive.cmd ui`. It opens in your browser: say what to build, watch the
agents work, message the lead, stop a run, and preview the result. Every spike on the brain and the traces is
something an agent really did. Runs started from the terminal in this folder show up too, and closing the
control room does not stop a run.

It listens on this computer only. It draws at your screen's full resolution. If the graphics
card cannot keep up it draws fewer fibres and fewer frames, but stays sharp. `tools/make_brain.py` grew the brain.

## Mac / Linux

```bash
python3 -m venv .venv && .venv/bin/pip install -e .
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
.venv/bin/hive "a web app that tracks my truck maintenance"
```

## Read this before the first run

- **Agents run real commands as you, without asking.** File tools are locked to the build folder and
  commands do not get environment variables that look like secrets, but a command can still reach anything
  your account can. For real isolation, run it in a virtual machine or container.
- **It spends real money.** The default cap is $10 per run. Requests already in flight when the cap is
  reached still finish, and the total is an estimate, so it can end slightly over. Set a hard spend limit
  in the Claude Console too.
- The default model, Claude Opus 5.6, needs 30-day data retention on your Claude account. Without it, use
  `--model claude-opus-5-5`.

## Options

| Option | What it does |
|---|---|
| `--budget 25` | Dollar cap for the run (default 10) |
| `--dir PATH` | Build in this folder. With no request, it continues the unfinished one there. With one, it changes what is there |
| `--file spec.txt` | Read a long request from a file |
| `--worker-model claude-sonnet-5-6` | Cheaper model for teammates |
| `--model`, `--effort` | Model for the lead and reviewer; how hard every agent thinks (`low` to `max`) |
| `--pass-env NAME` | Let agents' commands see one secret variable |

Without `--dir`, each build gets its own folder under `builds/`. Everything the agents said and did is in
`.hive/log.jsonl` inside it.

## How it works

```
you -> lead  -> hires teammates, who work at the same time and message each other
         ^           |
         |        reports
         +-----------+
       finish -> check command -> independent reviewer -> DONE
                     |                 |
                     +--- problems go back to the lead (3 reviews at most)
```

- `team.py`: hiring, messages, budget warning, the finish checks
- `agent.py`: one agent's conversation, inbox and tool loop
- `files.py`, `shell.py`: what agents can touch
- `eyes.py`: how agents see pages and pictures
- `prompts.py`: how each role behaves
- `ui.py`, `web/`: the control room

Agents check their own screens in a real browser (your Edge or Chrome, with a clean profile): desktop and phone
sizes, dark mode, clicking and typing. You see the same pictures in the control room. If the browser is somewhere
unusual, set `HIVE_BROWSER` to its full path.

Exit code is 0 only if the check passed and the reviewer approved.

## Tests

They run the real program against a fake Claude API, so they cost nothing.

```
pip install -e ".[dev]"
pytest
```
