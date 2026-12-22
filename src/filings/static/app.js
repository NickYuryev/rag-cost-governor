"use strict";
// Draws what the checker really did: every dot is a figure from the server’s event list.

const $ = (id) => document.getElementById(id);
const SVG = "http://www.w3.org/2000/svg";
const WORD = { confirmed: "Confirmed", wrong: "Wrong", outdated: "Out of date", unclear: "Needs detail", unconfirmed: "Can’t confirm", missed: "Not checked" };
const ORDER = ["wrong", "outdated", "unclear", "unconfirmed", "confirmed"];
const BINS = ["wrong", "outdated", "unclear", "unconfirmed", "confirmed", "missed"];
const REDUCED = matchMedia("(prefers-reduced-motion: reduce)");

// Diagram geometry, in viewBox units (840 x 250)
const MID = 118;
const NODES = {
  draft: { x: 12, label: "Your draft" },
  reader: { x: 180, label: "Reader" },
  guard: { x: 348, label: "Word-for-word check" },
  lookup: { x: 516, label: "Filing lookup" },
};
const NODE_W = 140, NODE_H = 56, BIN_X = 700, BIN_W = 128, BIN_H = 28;
const binY = (i) => 12 + i * 38;
const center = (n) => [NODES[n].x + NODE_W / 2, MID];

const WHAT = {
  draft: "What you pasted. Long drafts are split into parts of about 2,500 characters, so each part is read in one go.",
  reader: "A model lists each figure with its company, measure and year. It does not judge anything.",
  guard: "Code makes sure each listed figure, its sentence and its period really are in your draft. Anything the model made up stops here.",
  lookup: "Code finds the figure in the data the company tagged in its 10-K filings, then compares the year, unit, part of the business and rounding.",
};

const S = { info: null, job: null, since: 0, run: null, flights: [], filter: null, busy: false, lastDraft: "", timer: 0 };

function api(path, body) {
  const opts = { headers: { "X-App": "1" } };
  if (body !== undefined) {
    opts.method = "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  return fetch(path, opts).then(async (r) => {
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw new Error(data.error || "Something went wrong. Try again.");
    return data;
  });
}

const money = (x) => (x < 0.01 && x > 0 ? `$${x.toFixed(4)}` : `$${x.toFixed(2)}`);
const plural = (n, one, many) => `${n} ${n === 1 ? one : many}`;

function setState(text, kind) {
  const el = $("state");
  el.textContent = text;
  el.className = "state" + (kind ? " " + kind : "");
}

/* ---------- the diagram ---------- */

function el(name, attrs, parent) {
  const e = document.createElementNS(SVG, name);
  for (const [k, v] of Object.entries(attrs || {})) e.setAttribute(k, v);
  if (parent) parent.append(e);
  return e;
}

function drawFlow() {
  const svg = $("flow");
  svg.replaceChildren();
  const edges = el("g", {}, svg);
  const names = Object.keys(NODES);
  for (let i = 0; i < names.length - 1; i++) {
    el("path", { class: "edge", d: `M${NODES[names[i]].x + NODE_W} ${MID} H${NODES[names[i + 1]].x}` }, edges);
  }
  const lx = NODES.lookup.x + NODE_W;
  BINS.slice(0, 5).forEach((b, i) => {
    const y = binY(i) + BIN_H / 2;
    el("path", { class: "edge", d: `M${lx} ${MID} C${lx + 30} ${MID} ${BIN_X - 30} ${y} ${BIN_X} ${y}` }, edges);
  });
  // Stopped by the word-for-word check: straight to Can’t confirm
  const gy = binY(3) + BIN_H / 2, gx = NODES.guard.x + NODE_W / 2;
  el("path", { class: "edge side", d: `M${gx} ${MID + NODE_H / 2} V${MID + 62} H${BIN_X - 40} C${BIN_X - 20} ${MID + 62} ${BIN_X - 20} ${gy} ${BIN_X} ${gy}` }, edges);
  // Figures the reader did not list: straight to Not checked
  const my = binY(5) + BIN_H / 2, dx = NODES.draft.x + NODE_W / 2;
  el("path", { class: "edge side", d: `M${dx} ${MID + NODE_H / 2} V${my} H${BIN_X}` }, edges);

  for (const [key, n] of Object.entries(NODES)) {
    const g = el("g", { class: "node hit", "data-node": key, tabindex: "0", role: "button", "aria-label": `${n.label}: what it does` }, svg);
    el("rect", { x: n.x, y: MID - NODE_H / 2, width: NODE_W, height: NODE_H, rx: 8 }, g);
    el("text", { class: "name", x: n.x + 12, y: MID - 4 }, g).textContent = n.label;
    el("text", { class: "sub", x: n.x + 12, y: MID + 14, "data-sub": key }, g).textContent = "";
  }
  BINS.forEach((b, i) => {
    const g = el("g", { class: `bin hit ${b}`, "data-bin": b, tabindex: "0", role: "button", "aria-label": `Show figures marked ${WORD[b]}` }, svg);
    el("rect", { x: BIN_X, y: binY(i), width: BIN_W, height: BIN_H, rx: 6 }, g);
    el("text", { x: BIN_X + 10, y: binY(i) + 18 }, g).textContent = WORD[b];
    el("text", { class: "count", x: BIN_X + BIN_W - 10, y: binY(i) + 18, "text-anchor": "end", "data-count": b }, g).textContent = "0";
  });
  el("g", { "data-dots": "" }, svg);
  idleSubs();
}

function sub(node, text) {
  const t = document.querySelector(`[data-sub="${node}"]`);
  if (t) t.textContent = text;
}
function busyNode(node) {
  document.querySelectorAll("#flow .node").forEach((g) => g.classList.toggle("busy", g.dataset.node === node));
}
function idleSubs() {
  const i = S.info;
  sub("draft", "Waiting");
  sub("reader", i ? readerName(i.model) : "");
  sub("guard", "Nothing made up");
  sub("lookup", i ? `${i.facts.toLocaleString()} facts` : "");
}
function readerName(id) {
  const r = S.info && S.info.readers.find((x) => x.id === id);
  return r ? r.name : id;
}

function setBin(bin, n) {
  const c = document.querySelector(`[data-count="${bin}"]`);
  c.textContent = String(n);
  c.parentNode.classList.toggle("lit", n > 0);
}
function landed(status) {
  setBin(status, +document.querySelector(`[data-count="${status}"]`).textContent + 1);
}

// Each figure’s real route. Positions are only used to move the dot; the counts come from the server.
function route(ev) {
  const [dx] = center("draft"), [rx] = center("reader"), [gx] = center("guard"), [lx] = center("lookup");
  if (ev.kind === "missed") return [[dx, MID], [dx, binY(5) + BIN_H / 2], [BIN_X + 8, binY(5) + BIN_H / 2]];
  if (ev.stage === "guard") {
    const y = binY(3) + BIN_H / 2;
    return [[dx, MID], [rx, MID], [gx, MID], [gx, MID + 62], [BIN_X - 30, MID + 62], [BIN_X + 8, y]];
  }
  const y = binY(BINS.indexOf(ev.status)) + BIN_H / 2;
  return [[dx, MID], [rx, MID], [gx, MID], [lx, MID], [BIN_X + 8, y]];
}

function fly(ev, delay) {
  const status = ev.kind === "missed" ? "missed" : ev.status;
  const thisRun = S.run;
  let land;
  S.flights.push(new Promise((resolve) => (land = resolve)));
  // A dot that lands after the result is shown must not count twice
  const done = () => { if (!thisRun.final) { landed(status); explain(ev); } land(); };
  if (REDUCED.matches || document.hidden) return setTimeout(done, REDUCED.matches ? 0 : delay);
  const pts = route(ev);
  let total = 0;
  const lens = pts.slice(1).map((p, i) => { const d = Math.hypot(p[0] - pts[i][0], p[1] - pts[i][1]); total += d; return d; });
  let run = 0;
  const frames = pts.map((p, i) => {
    if (i) run += lens[i - 1];
    return { transform: `translate(${p[0]}px, ${p[1]}px)`, offset: run / total, opacity: 1 };
  });
  frames[0].opacity = 0;
  frames.push({ transform: frames[frames.length - 1].transform, opacity: 0 });
  frames[frames.length - 2].offset = 0.94;
  frames[frames.length - 1].offset = 1;
  for (let i = 1; i < frames.length - 2; i++) frames[i].offset *= 0.94;
  const dot = el("circle", { class: `dot ${status}`, r: 5, cx: 0, cy: 0, opacity: 0 }, document.querySelector("[data-dots]"));
  const a = dot.animate(frames, { duration: 1300, delay, easing: "linear", fill: "forwards" });
  a.onfinish = () => { dot.remove(); done(); };
  a.oncancel = done;
}

function explain(ev) {
  const line = $("latest");
  line.className = "";
  if (ev.kind === "missed") {
    line.textContent = `${ev.amount}: the reader didn’t list this figure, so it wasn’t checked.`;
    return;
  }
  const word = document.createElement("strong");
  word.className = `word ${ev.status}`;
  word.textContent = WORD[ev.status];
  line.replaceChildren(`${ev.amount}: `, word, `. ${ev.reason}`);
}

function resetFlow() {
  document.querySelector("[data-dots]").replaceChildren();
  BINS.forEach((b) => setBin(b, 0));
  closeCard();
}

/* ---------- the node card ---------- */

function openCard(node) {
  const r = S.run || {};
  const rows = {
    draft: [["Characters", r.chars != null ? r.chars.toLocaleString() : "Not yet"], ["Parts", r.parts ?? "Not yet"]],
    reader: [["Model", r.model || readerName(S.info.model)], ["Parts read", r.parts ? `${r.read} of ${r.parts}` : "Not yet"], ["Figures listed", r.listed ?? "Not yet"], ["Cost of this check", r.cost != null ? money(r.cost) : "Not yet"]],
    guard: [["Passed", r.lookups ?? "Not yet"], ["Stopped here", r.stopped ?? "Not yet"]],
    lookup: [["Figures looked up", r.lookups ?? "Not yet"], ["Average time", r.lookups ? `${(r.ms / r.lookups).toFixed(2)} ms` : "Not yet"], ["Facts loaded", S.info.facts.toLocaleString()], ["Companies", S.info.companies.length]],
  }[node];
  $("card-title").textContent = NODES[node].label;
  $("card-what").textContent = WHAT[node];
  $("card-numbers").replaceChildren(...rows.map(([k, v]) => {
    const d = document.createElement("div");
    const dt = document.createElement("dt"); dt.textContent = k;
    const dd = document.createElement("dd"); dd.textContent = v;
    d.append(dt, dd);
    return d;
  }));
  $("card").hidden = false;
  $("card").dataset.node = node;
  $("card-close").focus();
}
function closeCard() {
  const node = $("card").dataset.node;
  $("card").hidden = true;
  delete $("card").dataset.node;
  return node;
}

/* ---------- a check ---------- */

async function check() {
  if (S.busy) return;
  const draft = $("input").hidden ? S.lastDraft : $("input").value;
  if (!draft.trim()) {
    setState("Paste a draft first, or try the example.", "error");
    $("input").focus();
    return;
  }
  if (!S.info.has_key && draft !== S.info.example) {
    setState("No model key yet. Add OPENROUTER_API_KEY to .env and restart, or try the example.", "error");
    return;
  }
  S.busy = true;
  S.lastDraft = draft;
  if (S.run) S.run.final = true;
  S.run = { read: 0, lookups: 0, stopped: 0, ms: 0 };
  S.flights = [];
  S.filter = null;
  const go = $("go");
  go.disabled = true;
  go.setAttribute("aria-busy", "true");
  go.textContent = "Checking…";
  setState("Sending the draft", "busy");
  resetFlow();
  $("latest").textContent = "Sending the draft to the checker.";
  try {
    const { job } = await api("/api/check", { draft });
    S.job = job;
    S.since = 0;
    poll();
  } catch (e) {
    fail(e);
  }
}

async function poll() {
  clearTimeout(S.timer);
  if (!S.job) return;
  if (document.hidden) return; // picked up again by visibilitychange
  try {
    const out = await api(`/api/job?id=${encodeURIComponent(S.job)}&since=${S.since}`);
    S.since += out.events.length;
    $("spent").textContent = `${money(out.spent)} of ${money(S.info.max_usd)}`;
    let delay = 0;
    const step = Math.min(90, 3000 / Math.max(1, out.events.filter((e) => e.kind === "verdict").length));
    for (const ev of out.events) delay = apply(ev, delay, step);
    if (out.state === "running") {
      S.timer = setTimeout(poll, S.since ? 1000 : 250); // quicker until the first event arrives
    } else {
      S.job = null;
      // Show the result once every dot has landed, or after a few seconds if the window was hidden meanwhile
      const wait = new Promise((r) => setTimeout(r, delay + 5000));
      await Promise.race([Promise.all(S.flights), wait]);
      if (out.state === "done") finish(out.result); else fail(new Error(out.error));
    }
  } catch (e) {
    S.job = null;
    fail(e);
  }
}

function apply(ev, delay, step) {
  const r = S.run;
  if (ev.kind === "start") {
    Object.assign(r, { parts: ev.parts, chars: ev.chars, model: ev.model === "saved reading" ? "Saved reading of the example" : readerName(ev.model) });
    sub("draft", `${ev.chars.toLocaleString()} characters`);
    sub("reader", `0 of ${plural(ev.parts, "part", "parts")}`);
    busyNode("reader");
    setState(`Reading the draft, 0 of ${plural(ev.parts, "part", "parts")}`, "busy");
    $("latest").textContent = ev.model === "saved reading"
      ? "The example was read once and saved, so it works without a key. Every verdict is still worked out now."
      : `${readerName(ev.model)} is reading the draft and listing its figures.`;
  } else if (ev.kind === "read") {
    r.read += 1;
    sub("reader", `${r.read} of ${plural(r.parts, "part", "parts")}`);
    setState(`Reading the draft, ${r.read} of ${plural(r.parts, "part", "parts")}`, "busy");
    $("latest").textContent = `Part ${ev.part} read: ${plural(ev.found, "figure", "figures")} listed.`;
  } else if (ev.kind === "listed") {
    r.listed = ev.found;
    r.cost = ev.cost;
    $("cost").textContent = money(ev.cost);
    sub("reader", `${plural(ev.found, "figure", "figures")} listed`);
    busyNode("lookup");
    setState(`Checking ${plural(ev.found, "figure", "figures")}`, "busy");
  } else if (ev.kind === "verdict") {
    if (ev.stage === "guard") r.stopped += 1; else { r.lookups += 1; r.ms += ev.ms; }
    sub("guard", `${r.lookups} passed, ${r.stopped} stopped`);
    sub("lookup", `${plural(r.lookups, "figure", "figures")} looked up`);
    fly(ev, delay);
    return delay + step;
  } else if (ev.kind === "missed") {
    ev.amounts.forEach((amount, i) => fly({ kind: "missed", amount }, delay + i * step));
    return delay + ev.amounts.length * step;
  }
  return delay;
}

function done() {
  S.busy = false;
  const go = $("go");
  go.disabled = false;
  go.removeAttribute("aria-busy");
  go.textContent = "Check draft";
  busyNode(null);
}

function fail(e) {
  if (S.run) S.run.final = true;
  done();
  const msg = e instanceof TypeError ? "The checker isn’t running. Start it with filings app, then try again." : e.message;
  setState(msg, "error");
  $("latest").textContent = "The check stopped. Your draft is unchanged.";
  $("note").className = "note error";
  $("note").textContent = msg;
}

function finish(result) {
  S.run.final = true;
  document.querySelector("[data-dots]").replaceChildren();
  done();
  const v = result.verdicts;
  const n = (s) => v.filter((x) => x.status === s).length;
  const bad = n("wrong") + n("outdated");
  // The server’s list is the truth; the dots were only the journey there
  BINS.forEach((b) => {
    const count = b === "missed" ? result.missed.length : n(b);
    setBin(b, count);
    const dd = document.querySelector(`dd[data-n="${b}"]`);
    dd.textContent = String(count);
    if (count) dd.removeAttribute("data-zero"); else dd.setAttribute("data-zero", "");
  });
  $("counts").hidden = false;
  $("cost").textContent = money(result.cost);
  sub("draft", `${S.run.chars.toLocaleString()} characters`);
  if (!v.length) setState("No figures found to check.", "");
  else if (bad) setState(`${bad} of ${plural(v.length, "figure needs", "figures need")} fixing`, "done");
  else setState(`No errors found in ${plural(v.length, "figure", "figures")}`, "done");
  renderResults(result);
  mark(S.lastDraft, v);
  showEditing(false);
}

/* ---------- draft and results ---------- */

function showEditing(editing) {
  $("input").hidden = !editing;
  $("marked").hidden = editing;
  $("edit").hidden = editing;
}

function select(i, scroll) {
  document.querySelectorAll(".results li.on, mark.on").forEach((e) => e.classList.remove("on"));
  const li = document.querySelector(`.results li[data-i="${i}"]`);
  const m = document.querySelector(`mark[data-i="${i}"]`);
  if (li) { li.classList.add("on"); if (scroll) li.scrollIntoView({ block: "nearest" }); }
  if (m) { m.classList.add("on"); if (scroll && !li) m.scrollIntoView({ block: "nearest" }); }
}

function mark(draft, verdicts) {
  // Find each figure inside its own sentence, so a repeated number is marked in the right place
  const spots = [];
  verdicts.forEach((v, i) => {
    const s = draft.indexOf(v.claim.sentence);
    if (s < 0) return;
    let at = draft.indexOf(v.claim.amount, s);
    while (at >= 0 && spots.some((p) => at < p.end && at + v.claim.amount.length > p.at)) at = draft.indexOf(v.claim.amount, at + 1);
    if (at >= 0 && at < s + v.claim.sentence.length) spots.push({ at, end: at + v.claim.amount.length, i, status: v.status });
  });
  spots.sort((a, b) => a.at - b.at);
  const box = $("marked");
  box.replaceChildren();
  let pos = 0;
  for (const p of spots) {
    box.append(draft.slice(pos, p.at));
    const m = document.createElement("mark");
    m.className = p.status;
    m.dataset.i = p.i;
    m.textContent = draft.slice(p.at, p.end);
    m.tabIndex = 0;
    m.setAttribute("role", "button");
    m.setAttribute("aria-label", `${m.textContent}: ${WORD[p.status]}`);
    box.append(m);
    pos = p.end;
  }
  box.append(draft.slice(pos));
}

let lastResult = null;
function renderResults(result) {
  lastResult = result;
  const v = result.verdicts;
  const shown = v.map((x, i) => ({ x, i })).filter(({ x }) => !S.filter || x.status === S.filter)
    .sort((a, b) => ORDER.indexOf(a.x.status) - ORDER.indexOf(b.x.status));
  $("summary").textContent = !v.length ? "No figures found" : S.filter ? `${WORD[S.filter]} only` : "Results";
  $("show-all").hidden = !S.filter;
  document.querySelectorAll("#flow .bin").forEach((g) => g.classList.toggle("on", g.dataset.bin === S.filter));
  const open = v.filter((x) => x.status === "unclear" || x.status === "unconfirmed").length;
  const notes = [];
  if (!S.filter && open) notes.push(`${plural(open, "figure", "figures")} could not be settled.`);
  if (result.missed.length) notes.push(`Not checked: ${result.missed.join(", ")}.`);
  if (S.filter === "missed") notes.splice(0, notes.length, result.missed.length ? `The reader didn’t list ${result.missed.join(", ")}.` : "Every figure in the draft was listed.");
  if (!v.length && !result.missed.length) notes.push("The draft has no figures about the listed companies.");
  $("note").className = "note";
  $("note").textContent = notes.join(" ");
  const list = $("list");
  list.replaceChildren();
  if (S.filter === "missed") return;
  for (const { x, i } of shown) {
    const li = document.createElement("li");
    li.className = x.status;
    li.dataset.i = i;
    const top = document.createElement("div");
    top.className = "top";
    const a = document.createElement("span");
    a.className = "amount";
    const what = x.claim.metric === "other" ? "" : [x.claim.segment, x.claim.metric].filter(Boolean).join(" ") + (x.claim.growth ? " growth" : "");
    a.textContent = [x.claim.amount, what].filter(Boolean).join(", ");
    a.title = a.textContent;
    const s = document.createElement("span");
    s.className = "badge";
    s.textContent = WORD[x.status];
    top.append(a, s);
    const p = document.createElement("p");
    p.textContent = x.reason;
    li.append(top, p);
    if (x.source.startsWith("https://www.sec.gov/")) {
      const l = document.createElement("a");
      l.href = x.source;
      l.target = "_blank";
      l.rel = "noopener";
      l.textContent = "See it in the filing";
      li.append(l);
    }
    list.append(li);
  }
}

function filterTo(bin) {
  if (!lastResult) {
    $("latest").textContent = `Figures marked ${WORD[bin]} will collect here once you run a check.`;
    return;
  }
  S.filter = S.filter === bin ? null : bin;
  renderResults(lastResult);
  location.hash = "check";
}

/* ---------- views ---------- */

function view() {
  const name = (location.hash.slice(1) || "check").replace(/[^a-z]/g, "");
  const known = ["check", "companies", "settings"].includes(name) ? name : "check";
  document.querySelectorAll(".view").forEach((s) => (s.hidden = s.id !== `view-${known}`));
  document.querySelectorAll(".views a").forEach((a) => {
    if (a.dataset.view === known) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  });
  if (known === "settings") fillSettings();
  window.scrollTo(0, 0);
}

function fillCompanies() {
  const rows = S.info.companies.map((c) => {
    const tr = document.createElement("tr");
    const cells = [c.company, c.ticker, c.a === c.b ? `${c.a}` : `${c.a} to ${c.b}`, c.n];
    cells.forEach((t, i) => {
      const td = document.createElement("td");
      td.textContent = t;
      if (i === 1) td.className = "mono";
      if (i === 3) td.className = "num";
      tr.append(td);
    });
    return tr;
  });
  $("company-rows").replaceChildren(...rows);
  $("fact-count").textContent = `${S.info.facts.toLocaleString()} tagged figures in all.`;
}

function fillSettings() {
  const i = S.info;
  $("readers").replaceChildren(...i.readers.map((r) => {
    const label = document.createElement("label");
    const input = document.createElement("input");
    input.type = "radio";
    input.name = "model";
    input.value = r.id;
    input.checked = r.id === i.model;
    const name = document.createElement("span");
    name.className = "name";
    name.textContent = r.name;
    const meta = document.createElement("span");
    meta.className = "meta";
    meta.textContent = `Caught ${r.caught} of 80`;
    label.append(input, name, meta);
    return label;
  }));
  $("cap").value = i.max_usd;
  $("cap").removeAttribute("aria-invalid");
  $("cap-help").className = "help";
  $("cap-help").textContent = `Checks stop once this much has been spent. ${money(i.spent)} spent so far.`;
}

async function saveSettings(e) {
  e.preventDefault();
  const model = (document.querySelector('input[name="model"]:checked') || {}).value;
  const cap = Number($("cap").value);
  if (!$("cap").value || !(cap >= 0.1 && cap <= 100)) {
    $("cap").setAttribute("aria-invalid", "true");
    $("cap-help").className = "help error";
    $("cap-help").textContent = "Enter an amount between 0.10 and 100.";
    $("cap").focus();
    return;
  }
  const before = { model: S.info.model, cap: S.info.max_usd };
  const save = $("save");
  save.disabled = true;
  save.textContent = "Saving…";
  $("saved").className = "state";
  $("saved").textContent = "";
  try {
    const now = await api("/api/settings", { model, max_usd: cap });
    Object.assign(S.info, now);
    const changes = [];
    if (now.model !== before.model) changes.push(`reader is now ${readerName(now.model)}`);
    if (now.max_usd !== before.cap) changes.push(`cap is now ${money(now.max_usd)}`);
    $("saved").className = "state good";
    $("saved").textContent = changes.length ? `Saved: ${changes.join(", ")}.` : "Saved. Nothing changed.";
    railInfo();
  } catch (err) {
    $("saved").className = "state error";
    $("saved").textContent = err instanceof TypeError ? "The checker isn’t running, so nothing was saved." : err.message;
  } finally {
    save.disabled = false;
    save.textContent = "Save settings";
  }
}

function railInfo() {
  const i = S.info;
  $("spent").textContent = `${money(i.spent)} of ${money(i.max_usd)}`;
  $("keynote").textContent = i.has_key
    ? `Reading with ${readerName(i.model)}`
    : "No model key found, so only the example can be checked. Add OPENROUTER_API_KEY to .env and restart.";
  if (!S.busy) idleSubs();
}

/* ---------- start ---------- */

function wire() {
  $("go").addEventListener("click", check);
  $("example").addEventListener("click", () => {
    $("input").value = S.info.example;
    showEditing(true);
    check();
  });
  $("edit").addEventListener("click", () => {
    showEditing(true);
    $("input").value = S.lastDraft;
    $("input").focus();
  });
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) { e.preventDefault(); check(); }
  });
  $("show-all").addEventListener("click", () => { S.filter = null; renderResults(lastResult); });
  $("list").addEventListener("click", (e) => {
    const li = e.target.closest("li");
    if (li && !e.target.closest("a")) select(li.dataset.i, false);
  });
  const pickMark = (e) => {
    const m = e.target.closest("mark");
    if (!m) return;
    if (e.type === "keydown" && e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    if (S.filter && lastResult.verdicts[m.dataset.i].status !== S.filter) { S.filter = null; renderResults(lastResult); }
    select(m.dataset.i, true);
  };
  $("marked").addEventListener("click", pickMark);
  $("marked").addEventListener("keydown", pickMark);
  const hit = (e) => {
    const g = e.target.closest(".hit");
    if (!g) return;
    if (e.type === "keydown" && e.key !== "Enter" && e.key !== " ") return;
    e.preventDefault();
    if (g.dataset.node) {
      if ($("card").dataset.node === g.dataset.node) closeCard(); else openCard(g.dataset.node);
    } else filterTo(g.dataset.bin);
  };
  $("flow").addEventListener("click", hit);
  $("flow").addEventListener("keydown", hit);
  $("card-close").addEventListener("click", () => {
    const node = closeCard();
    const g = node && document.querySelector(`[data-node="${node}"]`);
    if (g) g.focus();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !$("card").hidden) $("card-close").click();
  });
  $("settings-form").addEventListener("submit", saveSettings);
  $("cap").addEventListener("input", () => { $("cap").removeAttribute("aria-invalid"); $("cap-help").className = "help"; });
  addEventListener("hashchange", view);
  document.addEventListener("visibilitychange", () => { if (!document.hidden && S.job) poll(); });
}

async function start() {
  drawFlow();
  wire();
  try {
    S.info = await api("/api/info");
  } catch (e) {
    setState(e instanceof TypeError ? "The checker isn’t running. Start it with filings app." : e.message, "error");
    return;
  }
  idleSubs();
  railInfo();
  fillCompanies();
  view();
  $("go").disabled = false;
  setState("Ready");
}

start();
