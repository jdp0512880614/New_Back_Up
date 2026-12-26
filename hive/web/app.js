import { Brain } from "/brain.js";

const $ = (id) => document.getElementById(id);
const token = document.querySelector("meta[name=hive-token]").content;
const brain = new Brain($("brain"), $("wires"), $("agents"));
const FEED_LIMIT = 500;

let run = null; // the open build
let builds = [];
let builtList = "";

// --- small helpers ---

function make(tag, props = {}, ...children) {
  const element = Object.assign(document.createElement(tag), props);
  element.append(...children);
  return element;
}

async function api(path, body) {
  const options = body ? { method: "POST", headers: { "X-Hive-Token": token }, body: JSON.stringify(body) } : {};
  let response;
  try {
    response = await fetch("/api/" + path, options);
  } catch {
    throw new Error("The control room is closed. Start it again, then reload this page.");
  }
  const data = await response.json();
  if (!response.ok) throw new Error(data.error);
  return data;
}

const inRun = (path) => `runs/${encodeURIComponent(run.id)}/${path}`;
const dollars = (n) => "$" + n.toFixed(2);
const clock = (seconds) => {
  const s = Math.max(0, Math.floor(seconds)), pad = (n) => String(n).padStart(2, "0");
  return s >= 3600 ? `${Math.floor(s / 3600)}:${pad(Math.floor(s / 60) % 60)}:${pad(s % 60)}` : `${Math.floor(s / 60)}:${pad(s % 60)}`;
};
const ago = (time) => {
  const m = (Date.now() / 1000 - time) / 60;
  return m < 1 ? "just now" : m < 60 ? `${Math.floor(m)} min ago` : m < 1440 ? `${Math.floor(m / 60)} h ago` : new Date(time * 1000).toLocaleDateString();
};
const STATUS = { running: "Running", done: "Done", unfinished: "Not finished" };

// --- what agents do, in words ---

function describe(name, input) {
  const code = (text) => make("code", { textContent: String(text ?? "").slice(0, 400) });
  switch (name) {
    case "run_command": return [input.background ? "Started " : "Ran ", code(input.command)];
    case "write_file": return ["Wrote ", code(input.path)];
    case "edit_file": return ["Edited ", code(input.path)];
    case "read_file": return ["Read ", code(input.path)];
    case "list_files": return ["Looked through the files"];
    case "hire": return [`Hired ${input.name}, ${input.role}`];
    case "wait_for_message": return ["Waiting for a message"];
    case "finish": return ["Submitted the work for checking"];
    case "verdict": return [input.passed ? "Approved the work" : "Rejected the work"];
    default: return [name];
  }
}

// --- the open build ---

function reset() {
  brain.clear();
  Object.assign(run, { agents: new Map(), tools: new Map(), marks: [], first: 0, latest: 0, spent: 0, cap: 0, end: null });
  $("names").replaceChildren();
  $("outcome").hidden = true;
}

function agent(name, role = "") {
  if (name === "user" || name === "system") return null;
  let found = run.agents.get(name);
  if (!found) {
    const element = make("div", { className: "agent idle" }, make("b", { textContent: name }), make("small", { textContent: role }), make("span"));
    found = { name, element, busy: null, spans: [] };
    run.agents.set(name, found);
    brain.add(name, element);
    $("names").append(make("span", { textContent: name }));
  }
  return found;
}

function setBusy(who, on, time) {
  if (!who || on === (who.busy !== null)) return;
  if (on) who.busy = time;
  else { who.spans.push([who.busy, time]); who.busy = null; }
  who.element.classList.toggle("idle", !on);
  brain.busy(who.name, on);
}

function add(event, className, ...body) {
  const feed = $("feed"), box = $("activity");
  const pinned = box.scrollHeight - box.scrollTop - box.clientHeight < 60;
  const name = event.kind === "mail" ? `${event.who === "user" ? "you" : event.who} to ${event.to}` : event.who;
  const row = make("li", { className }, make("div", { className: "top" }, make("b", { textContent: name }),
    make("time", { textContent: clock(event.time - run.first) })), ...body);
  feed.append(row);
  while (feed.children.length > FEED_LIMIT) feed.firstChild.remove();
  if (pinned) run.scroll = true;
  return row;
}

function take(event) {
  if (event.kind === "start" || !run.first) {
    reset();
    run.first = event.time;
    run.cap = event.budget || 0;
    if (event.kind === "start") {
      $("title").textContent = event.text;
      return;
    }
  }
  run.latest = event.time;
  run.spent = event.spent ?? run.spent;
  const live = Date.now() / 1000 - event.time < 6;
  const who = agent(event.who);
  const mark = (kind) => who && run.marks.push({ who: who.name, time: event.time, kind });

  switch (event.kind) {
    case "working": setBusy(who, true, event.time); break;
    case "idle": setBusy(who, false, event.time); break;
    case "tool": {
      if (event.text === "hire") agent(event.input.name, event.input.role);
      if (event.text === "send_message") break; // its delivery is shown instead
      const words = describe(event.text, event.input);
      who.element.lastChild.textContent = words.map((w) => w.textContent ?? w).join("");
      const detail = make("details", {}, make("summary", {}, ...words));
      const row = add(event, "", detail);
      if (event.id) run.tools.set(event.id, { row, detail });
      mark("tool");
      if (live) brain.fire(who.name);
      break;
    }
    case "result": {
      const tool = run.tools.get(event.id);
      run.tools.delete(event.id);
      if (tool) {
        tool.detail.append(make("pre", { textContent: event.text.slice(0, 20000) }));
        tool.row.classList.toggle("bad", !!event.failed);
      }
      if (event.failed) mark("bad");
      break;
    }
    case "say":
      who.element.lastChild.textContent = event.text.slice(0, 160);
      add(event, "", make("p", { textContent: event.text }));
      mark("tool");
      break;
    case "mail":
      agent(event.to);
      // The opening request is already the title, and the agent's last words are already in the feed.
      if (event.who === "user" && event.text.startsWith("Build this:")) break;
      if (!(event.to === "lead" && who && run.marks.at(-1)?.who === who.name && $("feed").lastChild?.textContent.endsWith(event.text)))
        add(event, "mail", make("p", { textContent: event.text }));
      mark("mail");
      if (live) brain.send(event.who, event.to);
      break;
    case "retry": case "crash":
      add(event, "bad", make("p", { textContent: (event.kind === "retry" ? "Trying again: " : "Crashed: ") + event.text }));
      mark("bad");
      break;
    case "end":
      for (const a of run.agents.values()) setBusy(a, false, event.time);
      run.end = event;
      break;
  }
}

function outcome() {
  const box = $("outcome"), end = run.end;
  box.hidden = run.running || !end;
  if (box.hidden) return;
  const button = (text, className, onclick) => make("button", { textContent: text, className, onclick });
  const buttons = make("div", {},
    button("See it", "go", () => show("preview")),
    button("Open folder", "line", () => api(inRun("open"), {}).catch(talkError)));
  if (!end.ok) buttons.prepend(button("Keep going", "go", () => again("")));
  box.className = end.ok ? "done" : "";
  box.replaceChildren(make("h2", { textContent: end.ok ? "Done, checked and reviewed" : "Not finished" }),
    make("p", { textContent: end.ok ? end.text : `${end.problems}\n\n${end.text}` }), buttons);
}

function render() {
  const status = run.running ? "running" : run.end?.ok ? "done" : "unfinished";
  document.body.dataset.status = status;
  $("state").textContent = STATUS[status];
  $("stop").hidden = !run.running;
  $("spent").textContent = dollars(run.spent);
  $("cap").textContent = run.cap ? `of ${dollars(run.cap)}` : "";
  $("fill").style.transform = `scaleX(${run.cap ? Math.min(1, run.spent / run.cap) : 0})`;
  $("note").placeholder = run.running ? "Tell the lead something" : "What should change?";
  $("send").textContent = run.running ? "Send" : "Build";
  outcome();
}

async function poll(mine) {
  let wait = 600;
  try {
    const data = await api(`runs/${encodeURIComponent(mine.id)}/events?after=${mine.next}`);
    if (run !== mine) return;
    mine.next = data.next;
    data.events.forEach(take);
    if (data.running !== mine.running) {
      mine.running = data.running;
      for (const id of ["files", "preview"]) if (!$(id).hidden) show(id);
      loadBuilds();
    }
    if (data.problem) $("talk-error").textContent = data.problem;
    if (data.events.length || data.running) render();
    else if (!mine.drawn) render();
    mine.drawn = true;
    if (mine.scroll) { $("activity").scrollTop = run.end && !run.running ? 0 : $("activity").scrollHeight; mine.scroll = false; }
    if (data.more) wait = 0;
    else if (!data.running) wait = 2500;
  } catch (error) {
    if (run !== mine) return;
    talkError(error);
    wait = 3000;
  }
  setTimeout(() => run === mine && poll(mine), wait);
}

function open(id) {
  run = { id, next: 0, running: null, scroll: true };
  reset();
  $("feed").replaceChildren();
  $("talk-error").textContent = $("note").value = "";
  $("title").textContent = builds.find((b) => b.id === id)?.request ?? "";
  document.body.dataset.view = "run";
  $("meter").hidden = false;
  toggleBuilds(false);
  show("activity");
  if (location.hash.slice(1) !== encodeURIComponent(id)) location.hash = encodeURIComponent(id);
  poll(run);
}

function goHome() {
  run = null;
  brain.clear();
  document.body.dataset.view = "home";
  delete document.body.dataset.status;
  $("meter").hidden = true;
  $("title").textContent = "";
  $("frame").removeAttribute("src");
  toggleBuilds(false);
  if (location.hash) location.hash = "";
  $("request").focus({ preventScroll: true });
}

// --- panels ---

const TABS = ["activity", "files", "preview"];
async function show(name) {
  for (const id of TABS) {
    $(id).hidden = id !== name;
    $("tab-" + id).setAttribute("aria-selected", id === name);
    $("tab-" + id).tabIndex = id === name ? 0 : -1;
  }
  const mine = run;
  try {
    if (name === "files") {
      $("file-view").hidden = true;
      $("file-list").hidden = false;
      const { files } = await api(inRun("files"));
      if (run !== mine) return;
      $("file-list").replaceChildren(...files.map((path) => make("li", {}, make("button", { textContent: path, onclick: () => readFile(path) }))));
    }
    if (name === "preview") {
      const { pages, origin } = await api(inRun("preview"), {});
      if (run !== mine) return;
      const none = !pages.length;
      $("preview-bar").hidden = $("frame").hidden = none;
      $("no-preview").hidden = !none;
      $("no-preview").textContent = run.running ? "No web page yet." : "This build has no web page to show. Its README says how to run it.";
      if (none) return;
      $("page").replaceChildren(...pages.map((p) => make("option", { textContent: p })));
      $("page").onchange = () => {
        $("pop").href = origin + "/" + $("page").value.split("/").map(encodeURIComponent).join("/");
        $("frame").src = $("pop").href;
      };
      $("page").onchange();
    }
  } catch (error) { talkError(error); }
}

async function readFile(path) {
  try {
    const { text } = await api(inRun("file?path=" + encodeURIComponent(path)));
    $("file-list").hidden = true;
    $("file-view").hidden = false;
    $("file-name").textContent = path;
    $("file-text").textContent = text;
    $("files").scrollTop = 0;
    $("file-back").focus();
  } catch (error) { talkError(error); }
}

async function loadBuilds() {
  try { ({ runs: builds } = await api("runs")); } catch { return; }
  const now = JSON.stringify([builds.map((b) => [b.id, b.status, ago(b.changed)]), run?.id]);
  if (now === builtList) return;
  builtList = now;
  $("build-list").replaceChildren(...(builds.length ? builds.map((b) => {
    const row = make("button", { onclick: () => open(b.id) }, make("b", { textContent: b.request }),
      make("small", { className: b.status, textContent: STATUS[b.status] }), make("small", { textContent: ago(b.changed) }));
    row.setAttribute("aria-current", run?.id === b.id);
    return make("li", {}, row);
  }) : [make("li", { className: "empty", textContent: "Nothing built yet." })]));
}

function toggleBuilds(on) {
  $("builds").hidden = !on;
  $("open-builds").setAttribute("aria-expanded", on);
  if (on) loadBuilds();
}

// --- forms ---

const talkError = (error) => ($("talk-error").textContent = error.message);
const settings = () => ({ budget: $("budget").value, effort: $("effort").value, worker_model: $("worker").value });

async function again(request) {
  const { id } = await api("runs", { ...settings(), run: run.id, request });
  open(id);
}

function submit(form, field, error, action) {
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const button = form.querySelector("button.go");
    button.disabled = true;
    error.textContent = "";
    try {
      await action(field.value.trim());
      field.value = "";
      grow(field);
    } catch (problem) { error.textContent = problem.message; }
    button.disabled = false;
  });
  field.addEventListener("input", () => grow(field));
  field.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); form.requestSubmit(); }
  });
}
const grow = (field) => { field.style.height = "auto"; field.style.height = field.scrollHeight + 2 + "px"; };

submit($("new"), $("request"), $("new-error"), async (request) => open((await api("runs", { ...settings(), request })).id));
submit($("talk"), $("note"), $("talk-error"), async (text) => {
  if (run.running) await api(inRun("message"), { text });
  else if (text) await again(text);
  else throw new Error("Say what to change first.");
});

$("stop").onclick = async () => {
  $("stop").disabled = true;
  try { await api(inRun("stop"), {}); } catch (error) { talkError(error); }
  setTimeout(() => ($("stop").disabled = false), 3000);
};
$("home").onclick = goHome;
$("open-builds").onclick = () => toggleBuilds($("builds").hidden);
$("file-back").onclick = () => show("files");
TABS.forEach((name, i) => {
  $("tab-" + name).onclick = () => show(name);
  $("tab-" + name).onkeydown = (e) => {
    const step = { ArrowRight: 1, ArrowLeft: -1 }[e.key];
    if (!step) return;
    const next = TABS[(i + step + TABS.length) % TABS.length];
    show(next);
    $("tab-" + next).focus();
  };
});
addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("builds").hidden) { toggleBuilds(false); $("open-builds").focus(); } });
addEventListener("pointerdown", (e) => { if (!$("builds").hidden && !e.target.closest("#builds, #open-builds")) toggleBuilds(false); });
addEventListener("hashchange", () => {
  const id = decodeURIComponent(location.hash.slice(1));
  if (id && id !== run?.id) open(id);
  else if (!id && run) goHome();
});

// --- the recording strip: when each agent was working, and every action it took ---

function traces() {
  requestAnimationFrame(traces);
  if (!run?.first) return;
  $("clock").textContent = clock((run.running ? Date.now() / 1000 : run.latest) - run.first);
  const canvas = $("traces"), box = canvas.getBoundingClientRect(), dpr = devicePixelRatio || 1;
  if (!box.width || !box.height) return;
  const w = Math.round(box.width * dpr), h = Math.round(box.height * dpr);
  if (canvas.width !== w || canvas.height !== h) Object.assign(canvas, { width: w, height: h });
  const pen = canvas.getContext("2d"), rem = parseFloat(getComputedStyle(document.documentElement).fontSize) * dpr;
  pen.clearRect(0, 0, w, h);
  const now = run.running ? Date.now() / 1000 : run.latest, span = Math.max(20, now - run.first);
  const left = 10 * rem, right = w - 1.75 * rem, x = (t) => left + ((t - run.first) / span) * (right - left);
  const agents = [...run.agents.values()], gap = h / (agents.length + 0.35);
  agents.forEach((a, i) => {
    const y = gap * (i + 0.72), tall = Math.min(gap * 0.6, 2.2 * rem);
    const name = $("names").children[i];
    name.style.top = y / dpr + "px";
    name.style.color = a.busy === null ? "var(--dim)" : "";
    pen.fillStyle = "#22262b";
    pen.fillRect(left, y, right - left, dpr);
    pen.fillStyle = "#8d9299";
    for (const [from, to] of a.busy === null ? a.spans : [...a.spans, [a.busy, now]]) pen.fillRect(x(from), y - dpr / 2, Math.max(dpr, x(to) - x(from)), 2 * dpr);
    for (const mark of run.marks) {
      if (mark.who !== a.name) continue;
      const mx = x(mark.time), size = tall * (mark.kind === "mail" ? 1 : 0.62);
      pen.strokeStyle = mark.kind === "tool" ? "#ecebe6" : "#ff5a2a";
      pen.lineWidth = 1.4 * dpr;
      pen.beginPath(); // a spike: sharp up, short undershoot
      const down = mark.kind === "bad" ? -1 : 1;
      pen.moveTo(mx - 0.12 * rem, y);
      pen.lineTo(mx, y - size * down);
      pen.lineTo(mx + 0.12 * rem, y + size * 0.28 * down);
      pen.lineTo(mx + 0.24 * rem, y);
      pen.stroke();
    }
  });
}
traces();

// --- start ---

await loadBuilds();
setInterval(loadBuilds, 5000);
const first = decodeURIComponent(location.hash.slice(1));
if (first) open(first);
else $("request").focus({ preventScroll: true });
