/* Video Learning web app. Plain JavaScript, no build step.
   Talks to the API at VL_CONFIG.apiBase (empty = same origin, as with `video-web`). */
"use strict";

const CFG = window.VL_CONFIG || { apiBase: "" };
const app = document.getElementById("app");
const state = { course: null, poll: null, config: null };

// ------------------------------------------------------------------ helpers

const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const $ = (sel, root = document) => root.querySelector(sel);
const token = () => localStorage.getItem("vl-token") || "";
let answerChain = Promise.resolve();
/** Record answers in order, one request at a time. */
function record(courseId, body) {
  answerChain = answerChain.then(() => api("POST", `/api/courses/${courseId}/answers`, body)).catch((e) => fail(e));
  return answerChain;
}

async function api(method, path, body) {
  const res = await fetch(CFG.apiBase + path, {
    method,
    headers: { "content-type": "application/json", "x-access-token": token() },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (res.status === 401) { askToken(); throw new Error("Access token needed"); }
  const type = res.headers.get("content-type") || "";
  const data = type.includes("json") ? await res.json() : await res.text();
  if (!res.ok) throw new Error((data && data.error) || `HTTP ${res.status}`);
  return data;
}

function askToken() {
  const t = prompt("Access token (from `terraform output -raw access_token`):", token());
  if (t !== null) { localStorage.setItem("vl-token", t.trim()); route(); }
}
$("#token-btn").hidden = !!CFG.local;
$("#token-btn").onclick = askToken;

/** Small Markdown renderer: headings, lists, bold/italic, code, links, tables, paragraphs. */
function md(src) {
  const inline = (t) => esc(t)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<b>$1</b>")
    .replace(/(^|[\s(])[*_]([^*_]+)[*_](?=[\s).,;:]|$)/g, "$1<i>$2</i>")
    .replace(/\[([^\]]+)\]\(&lt;?([^)]+?)&gt;?\)/g, (m, t, u) => /^(https?:|#)/.test(u) ? `<a href="${u}" target="_blank" rel="noopener">${t}</a>` : t);
  const lines = String(src || "").replace(/\r/g, "").split("\n");
  let html = "", list = null, para = [], i = 0;
  const flush = () => {
    if (para.length) { html += `<p>${inline(para.join(" "))}</p>`; para = []; }
    if (list) { html += `</${list}>`; list = null; }
  };
  while (i < lines.length) {
    const l = lines[i];
    if (l.startsWith("```")) {
      flush(); const code = []; i++;
      while (i < lines.length && !lines[i].startsWith("```")) code.push(lines[i++]);
      html += `<pre>${esc(code.join("\n"))}</pre>`; i++; continue;
    }
    if (/^\|.*\|\s*$/.test(l)) {
      flush(); const rows = [];
      while (i < lines.length && /^\|.*\|\s*$/.test(lines[i])) rows.push(lines[i++]);
      const cells = (r) => r.trim().slice(1, -1).split("|").map((c) => c.trim());
      const body = rows.filter((r, n) => n !== 1 || !/^\|[\s:|-]+\|$/.test(r.trim()));
      html += "<table>" + body.map((r, n) => `<tr>${cells(r).map((c) => n ? `<td>${inline(c)}</td>` : `<th>${inline(c)}</th>`).join("")}</tr>`).join("") + "</table>";
      continue;
    }
    let m;
    if ((m = l.match(/^(#{1,4})\s+(.*)/))) { flush(); const n = Math.min(m[1].length + 1, 4); html += `<h${n}>${inline(m[2])}</h${n}>`; }
    else if ((m = l.match(/^\s*[-*]\s+(.*)/))) { if (para.length) flush(); if (list !== "ul") { flush(); list = "ul"; html += "<ul>"; } html += `<li>${inline(m[1])}</li>`; }
    else if ((m = l.match(/^\s*\d+\.\s+(.*)/))) { if (para.length) flush(); if (list !== "ol") { flush(); list = "ol"; html += "<ol>"; } html += `<li>${inline(m[1])}</li>`; }
    else if (!l.trim() || /^---+$/.test(l.trim())) flush();
    else { if (list) flush(); para.push(l.trim()); }
    i++;
  }
  flush();
  return `<div class="md">${html}</div>`;
}

const STATUS = { new: "Not processed", queued: "Queued", transcribing: "Transcribing", studying: "Writing notes", exams: "Writing exam questions", chapters: "Making chapters", ready: "Ready", error: "Error" };
const badge = (s) => `<span class="badge ${esc(s)}">${esc(STATUS[s] || s)}</span>`;
const busy = (s) => ["queued", "transcribing", "studying", "exams", "chapters"].includes(s);
const fmtBytes = (n) => n > 1e9 ? (n / 1e9).toFixed(1) + " GB" : n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1e3)) + " kB";

function fail(err, where = app) {
  where.insertAdjacentHTML("afterbegin", `<div class="notice bad">${esc(err.message || err)}</div>`);
}

// ------------------------------------------------------------------ routing

window.addEventListener("hashchange", route);
async function route() {
  clearInterval(state.poll);
  document.onkeydown = null;
  const [, page, id, tab] = location.hash.split("/");
  try {
    if (!state.config) state.config = await api("GET", "/api/config");
    if (page === "c" && id) await coursePage(id, tab || "overview");
    else await coursesPage();
  } catch (e) { app.innerHTML = ""; fail(e); }
}

// ------------------------------------------------------------------ course list

async function coursesPage() {
  const courses = await api("GET", "/api/courses");
  const exams = state.config.exams.map((e) => `<option value="${esc(e.key)}">${esc(e.name)}</option>`).join("");
  app.innerHTML = `
    <div class="spread"><div><h1>Courses</h1><p class="muted">Upload a course's videos, subtitles or transcripts. Claude turns them into notes, flashcards, quizzes, exam practice and chapters.</p></div></div>
    <form class="panel row" id="new">
      <label style="flex:2 1 220px">Course name<input type="text" name="name" required placeholder="e.g. ISTQB Foundation 4.0"></label>
      <label style="flex:1 1 180px">Exam questions<select name="exam"><option value="">None</option>${exams}</select></label>
      <label style="flex:1 1 150px">Study packs<select name="per"><option value="module">One per module (folder)</option><option value="lesson">One per lesson</option></select></label>
      <button class="primary" style="align-self:end">Create course</button>
    </form>
    <div class="grid">${courses.map((c) => `
      <a class="panel course-card" href="#/c/${esc(c.id)}">
        <div class="spread"><b>${esc(c.name)}</b>${badge(c.status)}</div>
        <p class="muted small">${esc(c.message || "")}</p>
        <p class="small muted">${c.exam ? "Exam: " + esc(c.exam.toUpperCase()) + " · " : ""}created ${esc((c.created || "").slice(0, 10))}</p>
      </a>`).join("") || '<p class="muted">No courses yet.</p>'}</div>`;
  $("#new").onsubmit = async (ev) => {
    ev.preventDefault();
    const f = new FormData(ev.target);
    try {
      const c = await api("POST", "/api/courses", { name: f.get("name"), exam: f.get("exam"), per: f.get("per") });
      location.hash = `#/c/${c.id}/upload`;
    } catch (e) { fail(e); }
  };
}

// ------------------------------------------------------------------ course page

const TABS = [["overview", "Overview"], ["upload", "Upload"], ["notes", "Notes"], ["cards", "Flashcards"], ["quiz", "Quiz"], ["exam", "Exam"], ["feynman", "Feynman"], ["chapters", "Chapters"]];

async function coursePage(id, tab) {
  const c = state.course = await api("GET", `/api/courses/${id}`);
  const tabs = TABS.filter(([k]) => k !== "exam" || c.exam);
  app.innerHTML = `
    <div class="spread"><div><a href="#/" class="small">← Courses</a><h1>${esc(c.name)}</h1></div><div id="status"></div></div>
    <nav class="tabs">${tabs.map(([k, label]) => `<a href="#/c/${id}/${k}" class="${k === tab ? "on" : ""}">${label}</a>`).join("")}</nav>
    <section id="tab"></section>`;
  renderStatus(c);
  if (busy(c.status)) state.poll = setInterval(() => pollStatus(id, tab), 4000);
  const el = $("#tab");
  try { await ({ overview, upload, notes, cards, quiz, exam, feynman, chapters }[tab] || overview)(c, el); }
  catch (e) { fail(e, el); }
}

function renderStatus(c) {
  const warn = (c.warnings || []).length ? `<details class="small"><summary>${c.warnings.length} warning(s)</summary><ul>${c.warnings.map((w) => `<li>${esc(w)}</li>`).join("")}</ul></details>` : "";
  $("#status").innerHTML = `<div style="text-align:right">${badge(c.status)} ${busy(c.status) ? '<span class="spinner"></span>' : ""}<div class="small muted">${esc(c.message || "")}</div>${warn}</div>`;
}

async function pollStatus(id, tab) {
  try {
    const c = await api("GET", `/api/courses/${id}`);
    renderStatus(c);
    if (!busy(c.status)) { clearInterval(state.poll); if (["overview", "notes"].includes(tab)) route(); }
  } catch (e) { clearInterval(state.poll); }
}

async function overview(c, el) {
  const stats = c.units.length ? await api("GET", `/api/courses/${c.id}/stats`) : {};
  const stat = (k, label) => stats[k] ? `<div class="stat"><b>${stats[k].due + Math.min(stats[k].new, 10)}</b><span class="small muted">${label} to review today<br>${stats[k].total} total · ${stats[k].known} known well</span></div>` : "";
  el.innerHTML = `
    <div class="panel">
      <div class="stats">
        <div class="stat"><b>${c.uploads}</b><span class="small muted">files uploaded<br>${fmtBytes(c.upload_bytes || 0)}</span></div>
        <div class="stat"><b>${c.transcripts}</b><span class="small muted">lesson transcripts</span></div>
        <div class="stat"><b>${c.units.length}</b><span class="small muted">study packs</span></div>
        ${stat("cards", "flashcards")}${stat("quiz", "quiz questions")}${stat("exam", "exam questions")}
      </div>
    </div>
    <div class="panel">
      <h2 style="margin-top:0">What to do</h2>
      ${c.uploads ? "" : `<p>1. <a href="#/c/${c.id}/upload">Upload</a> the course: a folder of videos (with .srt/.vtt subtitles if you have them) or .txt transcripts.</p>`}
      ${c.status === "ready" || c.units.length ? `<p>Start with the <a href="#/c/${c.id}/notes">notes</a>, then review <a href="#/c/${c.id}/cards">flashcards</a> a few minutes a day: only the cards that are due come up.</p>` : ""}
      <div class="row"><button class="primary" id="process" ${busy(c.status) || !c.uploads ? "disabled" : ""}>${c.status === "new" ? "Process course" : "Process again (new uploads only)"}</button>
      <button id="delete">Delete course</button></div>
      <p class="small muted">Processing only does what's missing, so it's safe to run again after adding lessons.</p>
    </div>`;
  $("#process").onclick = async () => { try { await api("POST", `/api/courses/${c.id}/process`, {}); route(); } catch (e) { fail(e, el); } };
  $("#delete").onclick = async () => {
    if (!confirm(`Delete "${c.name}" and all its files? This can't be undone.`)) return;
    await api("DELETE", `/api/courses/${c.id}`); location.hash = "#/";
  };
}

// ------------------------------------------------------------------ upload

const ACCEPT = /\.(mp4|mkv|mov|webm|avi|m4v|m4a|mp3|opus|wav|flac|ogg|srt|vtt|txt|md)$/i;

function upload(c, el) {
  let files = [];
  el.innerHTML = `
    <div class="panel">
      <div class="drop" id="drop">
        <p><b>Drop a course folder or files here</b></p>
        <p class="small">Videos (.mp4, .webm, .m4a, .mp3…), subtitles (.srt, .vtt) or transcripts (.txt, .md). Sub-folders become modules.</p>
        <div class="row" style="justify-content:center">
          <button id="pick-dir">Choose folder…</button><button id="pick-files">Choose files…</button>
        </div>
        <input type="file" id="dir" webkitdirectory multiple hidden><input type="file" id="many" multiple hidden>
      </div>
      <div class="files" id="list"></div>
      <div class="bar" hidden id="bar"><i></i></div>
      <div class="row" style="margin-top:1rem"><button class="primary" id="go" disabled>Upload and process</button><span class="small muted" id="msg"></span></div>
      <p class="small muted">Videos with subtitles next to them (same name) use the subtitles; the rest are transcribed (Amazon Transcribe on AWS, Whisper locally). On AWS, use .mp4, .webm, .m4a or .mp3 for videos without subtitles.</p>
    </div>`;
  const list = $("#list", el), go = $("#go", el);
  const show = () => {
    list.innerHTML = files.map((f) => `<div><span>${esc(f.path)}</span><span class="muted">${fmtBytes(f.file.size)}</span></div>`).join("");
    go.disabled = !files.length;
    $("#msg", el).textContent = files.length ? `${files.length} file(s), ${fmtBytes(files.reduce((a, f) => a + f.file.size, 0))}` : "";
  };
  const add = (items) => {
    // A picked folder arrives as "Course/Module 1/x.mp4": drop the course folder itself.
    const paths = items.map((x) => x.path.replace(/^\/+/, ""));
    const tops = new Set(paths.map((p) => p.split("/")[0]));
    const strip = tops.size === 1 && paths.every((p) => p.includes("/"));
    items.forEach((x, n) => {
      const path = strip ? paths[n].split("/").slice(1).join("/") : paths[n];
      if (ACCEPT.test(path) && !files.some((f) => f.path === path)) files.push({ path, file: x.file });
    });
    files.sort((a, b) => a.path.localeCompare(b.path, undefined, { numeric: true }));
    show();
  };
  $("#pick-dir", el).onclick = () => $("#dir", el).click();
  $("#pick-files", el).onclick = () => $("#many", el).click();
  $("#dir", el).onchange = (e) => add([...e.target.files].map((f) => ({ path: f.webkitRelativePath || f.name, file: f })));
  $("#many", el).onchange = (e) => add([...e.target.files].map((f) => ({ path: f.name, file: f })));
  const drop = $("#drop", el);
  drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
  drop.ondragleave = () => drop.classList.remove("over");
  drop.ondrop = async (e) => {
    e.preventDefault(); drop.classList.remove("over");
    const out = [];
    const walk = (entry, dir) => new Promise((resolve) => {
      if (entry.isFile) entry.file((f) => { out.push({ path: dir + f.name, file: f }); resolve(); });
      else {
        const reader = entry.createReader(), all = [];
        const more = () => reader.readEntries(async (batch) => {
          if (!batch.length) { for (const x of all) await walk(x, dir + entry.name + "/"); resolve(); }
          else { all.push(...batch); more(); }
        });
        more();
      }
    });
    for (const item of [...e.dataTransfer.items]) { const en = item.webkitGetAsEntry && item.webkitGetAsEntry(); if (en) await walk(en, ""); }
    add(out);
  };
  go.onclick = async () => {
    go.disabled = true;
    const bar = $("#bar", el), msg = $("#msg", el);
    bar.hidden = false;
    try {
      const total = files.reduce((a, f) => a + f.file.size, 0) || 1;
      const done = new Map();
      const { uploads } = await api("POST", `/api/courses/${c.id}/uploads`, { files: files.map((f) => ({ path: f.path, type: f.file.type || "application/octet-stream" })) });
      const byPath = new Map(files.map((f) => [f.path, f.file]));
      let next = 0;
      const one = (u) => new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        const url = u.url.startsWith("/") ? CFG.apiBase + u.url : u.url;
        xhr.open("PUT", url);
        xhr.setRequestHeader("content-type", u.type);
        if (u.url.startsWith("/")) xhr.setRequestHeader("x-access-token", token());
        xhr.upload.onprogress = (ev) => { done.set(u.path, ev.loaded); const sent = [...done.values()].reduce((a, b) => a + b, 0); $("i", bar).style.width = `${(100 * sent / total).toFixed(1)}%`; msg.textContent = `Uploading… ${fmtBytes(sent)} of ${fmtBytes(total)}`; };
        xhr.onload = () => xhr.status < 300 ? resolve() : reject(new Error(`Upload of ${u.path} failed (HTTP ${xhr.status})`));
        xhr.onerror = () => reject(new Error(`Upload of ${u.path} failed (network or CORS)`));
        xhr.send(byPath.get(u.path));
      });
      const workers = Array.from({ length: 3 }, async () => { while (next < uploads.length) await one(uploads[next++]); });
      await Promise.all(workers);
      msg.textContent = "Uploaded. Starting processing…";
      await api("POST", `/api/courses/${c.id}/process`, {});
      location.hash = `#/c/${c.id}/overview`;
    } catch (e) { fail(e, el); go.disabled = false; }
  };
}

// ------------------------------------------------------------------ notes

async function notes(c, el) {
  if (!c.units.length) { el.innerHTML = `<div class="panel muted">No notes yet. ${busy(c.status) ? "They're being written now." : "Upload the course and process it first."}</div>`; return; }
  el.innerHTML = `<div class="panel">${c.units.map((u) => `
    <details class="unit" data-i="${u.index}"><summary>${esc(u.title)} <span class="muted small">· ${esc(u.unit)}</span></summary>
      <p class="muted">${esc(u.summary)}</p><div class="body"><span class="spinner"></span></div></details>`).join("")}</div>`;
  el.querySelectorAll("details.unit").forEach((d) => d.addEventListener("toggle", async () => {
    if (!d.open || d.dataset.loaded) return;
    d.dataset.loaded = 1;
    const pk = await api("GET", `/api/courses/${c.id}/units/${d.dataset.i}`);
    $(".body", d).innerHTML = `<h3>Key concepts</h3><ul>${pk.key_concepts.map((k) => `<li><b>${esc(k.term)}</b>: ${esc(k.explanation)}</li>`).join("")}</ul>` + md(pk.notes_markdown);
  }));
}

// ------------------------------------------------------------------ flashcards

async function cards(c, el) {
  const data = await api("GET", `/api/courses/${c.id}/practice?mode=cards&review=1&new=10`);
  const items = data.items;
  if (!items.length) { el.innerHTML = `<div class="panel"><h2 style="margin-top:0">All done for today</h2><p class="muted">No cards are due. Come back tomorrow, or <button class="link" id="all">practise 20 random cards</button>.</p></div>`; $("#all", el) && ($("#all", el).onclick = () => freeCards(c, el)); return; }
  runCards(c, el, items, data.kind);
}

async function freeCards(c, el) {
  const data = await api("GET", `/api/courses/${c.id}/practice?mode=cards&n=20`);
  runCards(c, el, data.items, data.kind);
}

function runCards(c, el, items, kind) {
  let i = 0, revealed = false, forgot = 0;
  const grades = [["forgot", "Forgot", "tomorrow"], ["hard", "Hard", ""], ["good", "Good", ""], ["easy", "Easy", ""]];
  const show = () => {
    if (i >= items.length) {
      document.onkeydown = null;
      el.innerHTML = `<div class="panel"><h2 style="margin-top:0">Session done</h2><p>${items.length} card(s) reviewed, ${forgot} to see again tomorrow.</p><button class="primary" onclick="route()">Check for more</button></div>`;
      return;
    }
    const it = items[i];
    revealed = false;
    el.innerHTML = `<div class="panel">
      <div class="spread progress-line"><span>Card ${i + 1} of ${items.length}</span><span>${esc(it.unit)}</span></div>
      <div class="card-face"><div>${esc(it.front)}<div class="card-back" id="back" hidden>${esc(it.back)}</div></div></div>
      <div id="act"><button class="primary" id="reveal" style="width:100%">Show answer <kbd>Space</kbd></button></div></div>`;
    $("#reveal", el).onclick = reveal;
  };
  const reveal = () => {
    revealed = true;
    $("#back", el).hidden = false;
    $("#act", el).innerHTML = `<div class="grades">${grades.map(([g, label, hint], n) => `<button data-g="${g}">${label} <kbd>${n + 1}</kbd><small>${hint}</small></button>`).join("")}</div>`;
    el.querySelectorAll("[data-g]").forEach((b) => (b.onclick = () => grade(b.dataset.g)));
  };
  const grade = async (g) => {
    if (g === "forgot") forgot++;
    const it = items[i++];
    show();
    record(c.id, { kind, key: it.key, quality: g });
  };
  document.onkeydown = (e) => {
    if (e.target.tagName === "TEXTAREA" || e.target.tagName === "INPUT") return;
    if (!revealed && (e.key === " " || e.key === "Enter")) { e.preventDefault(); reveal(); }
    else if (revealed && "1234".includes(e.key)) grade(grades[+e.key - 1][0]);
  };
  show();
}

// ------------------------------------------------------------------ quiz

async function quiz(c, el) {
  const data = await api("GET", `/api/courses/${c.id}/practice?mode=quiz&n=10`);
  if (!data.items.length) { el.innerHTML = `<div class="panel muted">No quiz questions yet.</div>`; return; }
  let i = 0, score = 0;
  const show = () => {
    if (i >= data.items.length) {
      el.innerHTML = `<div class="panel"><h2 style="margin-top:0">Score: ${score} / ${data.items.length}</h2><p class="muted">Wrong answers come back tomorrow in the review.</p><button class="primary" onclick="route()">Another 10</button></div>`;
      return;
    }
    const q = data.items[i];
    el.innerHTML = `<div class="panel">
      <div class="spread progress-line"><span>Question ${i + 1} of ${data.items.length} · score ${score}</span><span>${esc(q.unit)}</span></div>
      <h3>${esc(q.question)}</h3>
      <div class="options">${q.options.map((o, n) => `<button data-n="${n}">${"abcd"[n]}) ${esc(o)}</button>`).join("")}</div>
      <div id="after"></div></div>`;
    el.querySelectorAll("[data-n]").forEach((b) => (b.onclick = async () => {
      const pick = +b.dataset.n, right = pick === q.answer_index;
      if (right) score++;
      el.querySelectorAll("[data-n]").forEach((x) => { x.disabled = true; if (+x.dataset.n === q.answer_index) x.classList.add("right"); });
      if (!right) b.classList.add("wrong");
      $("#after", el).innerHTML = `<div class="explain"><b>${right ? "Correct." : "Not quite."}</b> ${esc(q.explanation)}</div><button class="primary" id="next" style="margin-top:1rem">Next →</button>`;
      $("#next", el).onclick = () => { i++; show(); };
      record(c.id, { kind: data.kind, key: q.key, quality: right ? 4 : 1 });
    }));
  };
  show();
}

// ------------------------------------------------------------------ exam

async function exam(c, el) {
  const data = await api("GET", `/api/courses/${c.id}/practice?mode=exam`);
  const ex = data.exam;
  if (!data.items.length) { el.innerHTML = `<div class="panel muted">No exam questions yet. They're written after the study packs when you process the course.</div>`; return; }
  const budget = ex.minutes && ex.questions ? ex.minutes * 60 / ex.questions * data.items.length : 0;
  el.innerHTML = `<div class="panel"><h2 style="margin-top:0">${esc(ex.name)}: mock exam</h2>
    <p>${data.items.length} questions${budget ? `, ${Math.round(budget / 60)} minutes (the real exam's pace)` : ""}${ex.pass_percent ? `. Pass mark ${ex.pass_percent}%` : ""}. You see the answers at the end, like the real exam.</p>
    <button class="primary" id="start">Start</button></div>`;
  $("#start", el).onclick = () => runExam(c, el, data, budget);
}

function runExam(c, el, data, budget) {
  const ex = data.exam, picks = new Array(data.items.length).fill(null), t0 = Date.now();
  let i = 0;
  const timer = setInterval(() => { const t = $("#timer", el); if (!t) return clearInterval(timer); const s = Math.round((Date.now() - t0) / 1000); t.textContent = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}` + (budget ? ` / ${Math.round(budget / 60)}:00` : ""); }, 1000);
  const show = () => {
    const q = data.items[i];
    el.innerHTML = `<div class="panel">
      <div class="spread progress-line"><span>Question ${i + 1} of ${data.items.length} ${q.level ? `<span class="badge">${esc(q.level)}${q.section ? " · " + esc(q.section) : ""}</span>` : ""}</span><span id="timer"></span></div>
      <h3>${esc(q.question)}</h3>
      <div class="options">${q.options.map((o, n) => `<button data-n="${n}" class="${picks[i] === n ? "picked" : ""}">${"abcd"[n]}) ${esc(o)}</button>`).join("")}</div>
      <div class="spread"><button id="prev" ${i ? "" : "disabled"}>← Back</button>
      <span class="small muted">${picks.filter((p) => p !== null).length} answered</span>
      ${i < data.items.length - 1 ? '<button class="primary" id="next">Next →</button>' : '<button class="primary" id="finish">Finish exam</button>'}</div></div>`;
    el.querySelectorAll("[data-n]").forEach((b) => (b.onclick = () => { picks[i] = +b.dataset.n; if (i < data.items.length - 1) { i++; } show(); }));
    $("#prev", el).onclick = () => { i--; show(); };
    $("#next", el) && ($("#next", el).onclick = () => { i++; show(); });
    $("#finish", el) && ($("#finish", el).onclick = finish);
  };
  const finish = () => {
    const left = picks.filter((p) => p === null).length;
    if (left && !confirm(`${left} question(s) unanswered. Finish anyway?`)) return;
    clearInterval(timer);
    const secs = (Date.now() - t0) / 1000;
    const right = data.items.map((q, n) => picks[n] === q.answer_index);
    const score = right.filter(Boolean).length, pct = Math.floor(100 * score / data.items.length);
    const levels = (ex.levels || []).map((lv) => { const idx = data.items.map((q, n) => q.level === lv ? n : -1).filter((n) => n >= 0); return idx.length ? `<div class="stat"><b>${idx.filter((n) => right[n]).length}/${idx.length}</b><span class="small muted">${esc(lv)}</span></div>` : ""; }).join("");
    const pass = ex.pass_percent ? pct >= ex.pass_percent : null;
    el.innerHTML = `<div class="panel">
      <div class="score ${pass === null ? "" : pass ? "good" : "bad"}">${pct}% ${pass === null ? "" : pass ? "· PASS" : "· not yet a pass"}</div>
      <p class="muted">${score} of ${data.items.length} right${ex.pass_percent ? ` (pass mark ${ex.pass_percent}%)` : ""} · ${(secs / 60).toFixed(1)} min${budget ? ` of ${Math.round(budget / 60)} allowed` : ""}</p>
      <div class="stats">${levels}</div></div>
      <div class="panel"><h2 style="margin-top:0">Review</h2>${data.items.map((q, n) => right[n] ? "" : `
        <div style="margin-bottom:1rem"><b>${n + 1}. ${esc(q.question)}</b>
        <p class="small">Your answer: ${picks[n] === null ? "none" : esc(q.options[picks[n]])}<br>Right answer: <b>${esc(q.options[q.answer_index])}</b></p>
        <div class="explain small">${esc(q.explanation)}</div></div>`).join("") || "<p>Everything right.</p>"}
      <button class="primary" onclick="route()">New mock exam</button></div>`;
    const answers = data.items.map((q, n) => picks[n] === null ? null : { kind: data.kind, key: q.key, quality: right[n] ? 4 : 1 }).filter(Boolean);
    if (answers.length) record(c.id, { answers });
  };
  show();
}

// ------------------------------------------------------------------ Feynman

async function feynman(c, el) {
  const concepts = await api("GET", `/api/courses/${c.id}/concepts`);
  if (!concepts.length) { el.innerHTML = `<div class="panel muted">No concepts yet. Process the course first.</div>`; return; }
  concepts.sort((a, b) => (b.is_due === true) - (a.is_due === true) || (a.last_score === null ? -1 : 0) - (b.last_score === null ? -1 : 0));
  const label = (k) => k.last_score === null ? '<span class="badge new">new</span>' : k.is_due ? '<span class="badge">due</span>' : `<span class="small muted">${k.last_score}/10</span>`;
  el.innerHTML = `<div class="split">
    <div class="panel"><h3 style="margin-top:0">Concepts</h3><div class="concepts">${concepts.map((k, n) => `<button data-n="${n}"><span>${esc(k.term)}<br><span class="small muted">${esc(k.unit)}</span></span>${label(k)}</button>`).join("")}</div></div>
    <div class="panel" id="work"><h2 style="margin-top:0">Learn by explaining</h2><p class="muted">Pick a concept and explain it in plain words, as if to someone new. Claude checks your explanation against the lesson transcript and tells you what's right, wrong (with the timestamp to rewatch) and missing.</p></div></div>`;
  const work = $("#work", el);
  el.querySelectorAll("[data-n]").forEach((b) => (b.onclick = () => {
    el.querySelectorAll("[data-n]").forEach((x) => x.classList.toggle("on", x === b));
    const k = concepts[+b.dataset.n];
    work.innerHTML = `<h2 style="margin-top:0">Explain: ${esc(k.term)}</h2><p class="small muted">${esc(k.unit)}</p>
      <textarea id="exp" placeholder="In your own words…"></textarea>
      <div class="row" style="margin-top:.6rem"><button class="primary" id="check">Check my explanation</button><span id="wait" class="small muted"></span></div><div id="fb" class="fb"></div>`;
    $("#exp", work).focus();
    $("#check", work).onclick = async () => {
      const text = $("#exp", work).value.trim();
      if (!text) return;
      $("#check", work).disabled = true;
      $("#wait", work).innerHTML = '<span class="spinner"></span> Checking against the transcript (up to a minute)…';
      try {
        const f = await api("POST", `/api/courses/${c.id}/feynman`, { concept: k.id, explanation: text });
        const list = (title, items) => items && items.length ? `<h3>${title}</h3><ul>${items.map((x) => `<li>${x}</li>`).join("")}</ul>` : "";
        $("#fb", work).innerHTML = `
          <div class="score ${f.score >= 8 ? "good" : f.score >= 5 ? "mid" : "bad"}">${f.score}/10</div><p>${esc(f.verdict)}</p>
          ${list("Right", f.correct.map(esc))}
          ${list("Wrong", f.wrong.map((w) => `${esc(w.claim)} → ${esc(w.correction)}${w.timestamp ? ` <span class="badge">rewatch ${esc(w.timestamp)}</span>` : ""}`))}
          ${list("Missing", f.missing.map(esc))}
          ${list("Jargon you didn't explain", f.jargon.map(esc))}
          <h3>A plainer way to say it</h3><div class="explain">${esc(f.better_explanation)}</div>
          <h3>Test yourself next</h3><p>${esc(f.follow_up_question)}</p>
          <p class="small muted">Next review of this concept: ${esc(f.next_review)}. Edit your explanation above and check again to improve it.</p>`;
      } catch (e) { fail(e, work); }
      $("#check", work).disabled = false;
      $("#wait", work).textContent = "";
    };
  }));
}

// ------------------------------------------------------------------ chapters

async function chapters(c, el) {
  const d = await api("GET", `/api/courses/${c.id}/chapters`);
  const names = Object.keys(d.lessons || {}).sort((a, b) => a.localeCompare(b, undefined, { numeric: true }));
  if (!names.length) { el.innerHTML = `<div class="panel muted">No chapters yet. They're made last when you process the course.</div>`; return; }
  el.innerHTML = `<div class="panel">${md(d.skip_md)}</div>` + names.map((n) => {
    const l = d.lessons[n];
    return `<div class="panel"><h3 style="margin-top:0">${esc(n)}</h3><p class="muted small">${esc(l.lesson_summary)}</p>
      ${l.chapters.map((ch) => `<div class="chapter ${ch.skip ? "skip" : ""}"><span class="ts">${esc(ch.start)}</span>
        <span><b>${esc(ch.title)}</b><br><span class="small muted">${esc(ch.summary)}${ch.repeats ? ` · repeats ${esc(ch.repeats)}` : ""}${ch.skip_reason ? `. ${esc(ch.skip_reason)}` : ""}</span></span>
        <span>${ch.skip ? '<span class="badge skip">skip</span>' : ch.repeats ? '<span class="badge new">partly repeat</span>' : ""}</span></div>`).join("")}
      <details class="small" style="margin-top:.6rem"><summary>YouTube chapter list</summary><pre>${esc(l.chapters.map((ch) => `${ch.start} ${ch.title}`).join("\n"))}</pre></details></div>`;
  }).join("");
}

route();
