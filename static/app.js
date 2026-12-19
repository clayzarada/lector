// Lector: library, reader with hover analysis, saved words, settings.
"use strict";

const $ = (s, el = document) => el.querySelector(s);
const $$ = (s, el = document) => [...el.querySelectorAll(s)];
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const LANGS = { de: "German", la: "Latin" };
const CASE_NAME = { nom: "nominative", gen: "genitive", dat: "dative", acc: "accusative", abl: "ablative", voc: "vocative", loc: "locative" };
const CASES_BY_LANG = { de: ["nom", "acc", "dat", "gen"], la: ["nom", "gen", "dat", "acc", "abl", "voc"] };

// On the phone (android/), the app answers these calls itself instead of the Python server.
const MOBILE = !!window.LectorNative;
if (MOBILE) document.documentElement.classList.add("mobile");

async function api(path, opts = {}) {
  if (MOBILE) {
    const r = JSON.parse(LectorNative.call(opts.method || "GET", path, opts.body == null ? "null" : JSON.stringify(opts.body)));
    if (r.status >= 400) throw new Error(r.body?.detail || `Error ${r.status}`);
    return r.body;
  }
  const o = { ...opts };
  if (o.body && !(o.body instanceof FormData)) { o.body = JSON.stringify(o.body); o.headers = { "Content-Type": "application/json" }; }
  const r = await fetch(path, o);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.detail || `Error ${r.status}`);
  return data;
}

function toast(msg, ms = 2600) {
  const t = $("#toast");
  t.textContent = msg; t.hidden = false;
  clearTimeout(toast.t); toast.t = setTimeout(() => (t.hidden = true), ms);
}

let S = {};          // settings
const R = {          // reader state
  book: null, chapter: null, chIdx: 0, data: null, chunkOf: [], state: [], queue: [], active: 0, obs: null,
};

// ---------- navigation ----------
function show(view) {
  $$(".view").forEach(v => (v.hidden = v.id !== view));
  $("#mainnav").hidden = view === "reader";
  $("#readerbar").hidden = view !== "reader";
  document.body.classList.toggle("reading", view === "reader");
  $$("#mainnav button").forEach(b => b.classList.toggle("on", b.dataset.go === view));
  hidePop(true);
}

function go(view) {
  if (view === "library") { location.hash = ""; loadLibrary(); }
  if (view === "words") { location.hash = "words"; loadWords(); }
  if (view === "settings") { location.hash = "settings"; loadSettings(); }
  show(view);
}
document.addEventListener("click", e => { const b = e.target.closest("[data-go]"); if (b) go(b.dataset.go); });

// ---------- library ----------
async function loadLibrary() {
  const books = await api("/api/books");
  const shelf = $("#shelf");
  if (!books.length) {
    if (MOBILE) {
      shelf.innerHTML = `<div class="empty">No library on this phone yet. On your PC, open Lector › Settings › Phone and choose <b>Send library to phone</b>. It arrives in Documents/Lector${(await api("/api/phone")).files ? "" : ", which Lector can read once you allow <b>All files access</b> for it in Android's settings"}.</div>`;
      return;
    }
    shelf.innerHTML = `<div class="empty">No books yet. Add one with <b>+ Add a book</b>: a .txt, .pdf or .epub file, or a web address from Zeno.org, Project Gutenberg or The Latin Library.</div>`;
    return;
  }
  shelf.innerHTML = books.map(b => {
    const pct = b.lines ? Math.round(100 * b.analyzed / b.lines) : 0;
    return `<div class="book" data-id="${b.id}">
      <span class="lang">${esc(LANGS[b.lang] || b.lang)}</span>
      <div class="t">${esc(b.title)}</div>
      <div class="a">${esc(b.author || "")}</div>
      <div class="meta"><span>${b.chapters} ${b.chapters === 1 ? "part" : "parts"} · ${b.lines.toLocaleString()} ${b.kind === "verse" ? "lines" : "passages"}</span><span title="Analyzed ahead of time">${pct}% prepared</span></div>
      <div class="bar"><i style="width:${pct}%"></i></div>
      <button class="ghost menu" data-menu="${b.id}" title="Edit or remove">⋯</button>
    </div>`;
  }).join("");
}

$("#shelf").addEventListener("click", e => {
  const m = e.target.closest("[data-menu]");
  if (m) { e.stopPropagation(); bookMenu(+m.dataset.menu); return; }
  const b = e.target.closest(".book");
  if (b) openBook(+b.dataset.id);
});

async function bookMenu(id) {
  const b = await api(`/api/books/${id}`);
  modal(`<h2>Edit book</h2>
    <div class="field"><label>Title</label><input type="text" id="eTitle" value="${esc(b.title)}"></div>
    <div class="field"><label>Author</label><input type="text" id="eAuthor" value="${esc(b.author)}"></div>
    <div class="field"><label>Language</label><select id="eLang">${Object.entries(LANGS).map(([k, v]) => `<option value="${k}" ${k === b.lang ? "selected" : ""}>${v}</option>`).join("")}</select></div>
    <p class="muted">Source: ${esc(b.source)}</p>
    <div class="actions" style="justify-content:space-between">
      <button id="eDel">Remove from library</button>
      <span><button data-close>Cancel</button> <button class="primary" id="eSave">Save</button></span>
    </div>`);
  $("#eSave").onclick = async () => {
    await api(`/api/books/${id}`, { method: "PATCH", body: { title: $("#eTitle").value, author: $("#eAuthor").value, lang: $("#eLang").value } });
    closeModal(); loadLibrary();
  };
  $("#eDel").onclick = async () => {
    if (!confirm(`Remove "${b.title}" and its saved analyses from the library? This can't be undone.`)) return;
    await api(`/api/books/${id}`, { method: "DELETE" });
    closeModal(); loadLibrary();
  };
}

// ---------- modal ----------
function modal(html) {
  $("#sheet").innerHTML = html;
  $("#modal").hidden = false;
}
function closeModal() { $("#modal").hidden = true; clearInterval(modal.poll); }
$("#modal").addEventListener("click", e => { if (e.target.id === "modal" || e.target.closest("[data-close]")) closeModal(); });

// ---------- importing ----------
$("#addBtn").onclick = () => importDialog("file");

function importDialog(tab) {
  modal(`<h2>Add a book</h2>
    <div class="tabs">
      <button data-tab="file" class="${tab === "file" ? "on" : ""}">File</button>
      <button data-tab="url" class="${tab === "url" ? "on" : ""}">Web address</button>
      <button data-tab="paste" class="${tab === "paste" ? "on" : ""}">Paste text</button>
    </div>
    <div id="tabBody"></div>
    <div class="field"><label>Language</label>
      <div class="choice">${Object.entries(LANGS).map(([k, v], i) => `<label><input type="radio" name="iLang" value="${k}" ${i === 0 ? "checked" : ""}>${v}</label>`).join("")}</div></div>
    <div class="field"><label>Form</label>
      <div class="choice">
        <label><input type="radio" name="iKind" value="auto" checked>Detect<small>Lector decides</small></label>
        <label><input type="radio" name="iKind" value="verse">Poetry<small>keeps every line</small></label>
        <label><input type="radio" name="iKind" value="prose">Prose<small>joins paragraphs</small></label>
      </div></div>
    <div class="row"><div class="field" style="flex:2"><label>Title <span class="muted">(optional)</span></label><input type="text" id="iTitle"></div>
      <div class="field" style="flex:1.4"><label>Author <span class="muted">(optional)</span></label><input type="text" id="iAuthor"></div></div>
    <div class="status" id="iStatus"></div>
    <div class="actions"><button data-close>Cancel</button><button class="primary" id="iGo">Add to library</button></div>`);
  const bodies = {
    file: `<div class="field"><div class="drop" id="drop">Drop a .txt, .pdf or .epub file here, or click to choose one<div id="fname" class="muted"></div></div>
      <input type="file" id="iFile" accept=".txt,.text,.md,.pdf,.epub,.lector" hidden></div>`,
    url: `<div class="field"><label>Web address</label><input type="url" id="iUrl" placeholder="http://www.zeno.org/Literatur/M/...">
      <p class="muted" style="font-size:13px">Works well with Zeno.org (a whole work from its contents page), Project Gutenberg plain-text links, The Latin Library and Wikisource pages.</p></div>`,
    paste: `<div class="field"><textarea id="iText" placeholder="Paste the text here. Lines starting with Kapitel, Buch, Liber... become chapters."></textarea></div>`,
  };
  const setTab = t => {
    tab = t;
    $$(".tabs button").forEach(b => b.classList.toggle("on", b.dataset.tab === t));
    $("#tabBody").innerHTML = bodies[t];
    if (t === "file") {
      const drop = $("#drop"), inp = $("#iFile");
      drop.onclick = () => inp.click();
      inp.onchange = () => ($("#fname").textContent = inp.files[0]?.name || "");
      drop.ondragover = e => { e.preventDefault(); drop.classList.add("over"); };
      drop.ondragleave = () => drop.classList.remove("over");
      drop.ondrop = e => { e.preventDefault(); drop.classList.remove("over"); inp.files = e.dataTransfer.files; inp.onchange(); };
    }
  };
  $$(".tabs button").forEach(b => (b.onclick = () => setTab(b.dataset.tab)));
  setTab(tab);
  $("#iGo").onclick = async () => {
    const lang = $("input[name=iLang]:checked").value, kind = $("input[name=iKind]:checked").value;
    const title = $("#iTitle").value, author = $("#iAuthor").value;
    const st = $("#iStatus");
    st.className = "status"; st.textContent = "Working…";
    $("#iGo").disabled = true;
    try {
      let res;
      if (tab === "file") {
        const f = $("#iFile").files[0];
        if (!f) throw new Error("Choose a file first.");
        const fd = new FormData();
        fd.append("file", f); fd.append("lang", lang); fd.append("kind", kind); fd.append("title", title); fd.append("author", author);
        res = await api("/api/import/file", { method: "POST", body: fd });
      } else if (tab === "url") {
        res = await api("/api/import/url", { method: "POST", body: { url: $("#iUrl").value, lang, kind, title, author } });
      } else {
        res = await api("/api/import/paste", { method: "POST", body: { text: $("#iText").value, lang, kind, title, author } });
      }
      let bookId = res.book_id;
      while (res.job && !bookId) {
        await new Promise(r => setTimeout(r, 700));
        const j = await api(`/api/jobs/${res.job}`);
        st.textContent = j.status || "Working…";
        if (j.error) throw new Error(j.error);
        if (j.done) bookId = j.book_id;
      }
      closeModal();
      openBook(bookId);
    } catch (err) {
      st.className = "status err"; st.textContent = err.message;
      $("#iGo").disabled = false;
    }
  };
}

// ---------- reader ----------
// Words already saved from this book (lemma), so the popup can say "Saved" instead of offering it again.
const saved = new Set();
async function loadSaved(bookId) {
  saved.clear();
  try { for (const v of await api("/api/vocab")) if (v.book_id === bookId) saved.add(v.lemma); } catch {}
}

async function openBook(id, chIdx) {
  R.book = await api(`/api/books/${id}`);
  loadSaved(id);
  await loadMarks(id);
  show("reader");
  $("#rBook").textContent = R.book.title;
  renderToc();
  const idx = chIdx ?? R.book.pos_chapter ?? 0;
  await openChapter(Math.min(idx, R.book.chapters.length - 1), chIdx == null ? R.book.pos_seg : 0);
}

function renderToc() {
  const verse = R.book.kind === "verse";
  $("#toc").innerHTML = R.book.chapters.map(c => {
    const pct = c.lines ? Math.round(100 * c.analyzed / c.lines) : 0;
    return `<button data-ch="${c.idx}" class="${c.idx === R.chIdx ? "on" : ""}"><span>${esc(c.title)}</span><small title="${pct}% prepared">${c.lines}${verse ? "" : "¶"}${pct === 100 ? " ✓" : ""}</small></button>`;
  }).join("");
}
$("#toc").addEventListener("click", e => {
  const b = e.target.closest("[data-ch]");
  if (!b) return;
  if (matchMedia("(max-width: 720px)").matches) $("#toc").hidden = true;   // on a phone the list covers the text
  openChapter(+b.dataset.ch, 0);
});
$("#tocBtn").onclick = () => { $("#toc").hidden = !$("#toc").hidden; layoutMarginSoon(); };

async function openChapter(idx, seg = 0) {
  const ch = R.book.chapters[idx];
  R.chIdx = idx;
  R.chapter = ch;
  R.queue = []; R.active = 0;
  if (R.obs) R.obs.disconnect();
  $("#rChapter").textContent = ch.title;
  $$("#toc button").forEach(b => b.classList.toggle("on", +b.dataset.ch === idx));
  $("#text").innerHTML = `<p class="muted" style="text-align:center">Opening…</p>`;
  const d = await api(`/api/chapters/${ch.id}`);
  R.data = d;
  R.chunkOf = [];
  d.chunks.forEach(([a, b], n) => { for (let i = a; i <= b; i++) R.chunkOf[i] = n; });
  R.state = d.chunks.map(([a, b]) => (d.segs.slice(a, b + 1).every(s => d.analysis[s.id]) ? "done" : "pending"));
  renderChapter();
  const target = $(`.ln[data-p="${seg}"]`);
  if (target && seg > 0) target.scrollIntoView({ block: "start" }); else window.scrollTo(0, 0);
  if (seg > 0) window.scrollBy(0, -70);
  savePos();
  observeChunks();
}

function renderChapter() {
  const d = R.data, verse = d.kind === "verse";
  const el = $("#text");
  el.className = (verse ? "verse" : "prose") + (S.translations ? " showtrans" : "");
  let h = `<h2 class="ch">${esc(d.title)}</h2>` + (d.intro ? `<p class="intro">${esc(d.intro)}</p>` : "");
  d.segs.forEach((s, p) => {
    const a = d.analysis[s.id];
    const words = s.tokens.map(([t, i], k) => {
      if (i >= 0) return `<span class="w" data-p="${p}" data-i="${i}"${caseAttr(a, i)}>${esc(t)}</span>`;
      // a chapter number at the start of a paragraph ("[12] Gallia est...") becomes a small label
      const m = k === 0 && /^\s*\[(\d+)\]\s*(.*)$/s.exec(t);
      return m ? `<span class="cn" title="Chapter ${m[1]}">${m[1]}</span>${esc(m[2])}` : esc(t);
    }).join("");
    const tag = verse ? "div" : "span";
    const n = p + 1;
    const num = verse ? `<span class="num">${n === 1 || n % 5 === 0 ? n : ""}</span>` : "";
    const st = R.state[R.chunkOf[p]];
    h += `<${tag} class="ln${s.para ? " para" : ""}${st !== "done" ? " pending" : ""}" data-p="${p}">${num}<span class="lt">${words}</span>` +
      `<span class="tr">${esc(a?.t || "")}</span></${tag}>${verse ? "" : " "}`;
  });
  el.innerHTML = h;
  // chapter navigation
  const prev = R.book.chapters[R.chIdx - 1], next = R.book.chapters[R.chIdx + 1];
  $("#chapnav").innerHTML = (prev ? `<button data-ch="${R.chIdx - 1}">← ${esc(prev.title)}</button>` : "<span></span>") +
    (next ? `<button class="primary" data-ch="${R.chIdx + 1}">${esc(next.title)} →</button>` : "");
  renderLegend();
  paintMarks();
}
$("#chapnav").addEventListener("click", e => { const b = e.target.closest("[data-ch]"); if (b) openChapter(+b.dataset.ch, 0); });

function caseAttr(a, i) {
  const c = a?.w?.[i]?.case;
  return c ? ` data-case="${c}"` : "";
}

function renderLegend() {
  const cs = CASES_BY_LANG[R.data?.lang] || CASES_BY_LANG.de;
  $("#legend").innerHTML = cs.map(c => `<span><i style="background:var(--${c})"></i>${CASE_NAME[c]}</span>`).join("");
}

// Apply newly arrived analyses to the page.
function applyAnalysis(map) {
  Object.assign(R.data.analysis, map);
  const posOf = {};
  R.data.segs.forEach((s, p) => (posOf[s.id] = p));
  for (const [sid, a] of Object.entries(map)) {
    const p = posOf[sid];
    if (p == null) continue;
    const ln = $(`.ln[data-p="${p}"]`);
    if (!ln) continue;
    $$(".w", ln).forEach(w => {
      const c = a.w?.[+w.dataset.i]?.case;
      if (c) w.dataset.case = c; else delete w.dataset.case;
    });
    $(".tr", ln).textContent = a.t || "";
  }
  if (S.translations) layoutMarginSoon();
}

function markChunk(n, state) {
  R.state[n] = state;
  const [a, b] = R.data.chunks[n];
  for (let p = a; p <= b; p++) {
    const ln = $(`.ln[data-p="${p}"]`);
    if (!ln) continue;
    ln.classList.toggle("pending", state !== "done");
    ln.classList.toggle("working", state === "working");
  }
}

// Passages are analyzed as they come near the screen, a few at a time, nearest first.
const MAX_ACTIVE = 4;
function want(n, urgent = false) {
  if (MOBILE) return;   // the phone reads what the PC prepared; it doesn't call Claude itself
  if (n == null || n < 0 || n >= R.state.length || R.state[n] === "done" || R.state[n] === "working") return;
  R.queue = R.queue.filter(x => x !== n);
  if (urgent) R.queue.unshift(n); else R.queue.push(n);
  pump();
}

function pump() {
  while (R.active < MAX_ACTIVE && R.queue.length) {
    const n = R.queue.shift();
    if (R.state[n] === "done" || R.state[n] === "working") continue;
    const chId = R.data.id;
    R.active++;
    markChunk(n, "working");
    api(`/api/chapters/${chId}/chunks/${n}`, { method: "POST" })
      .then(map => {
        if (R.data.id !== chId) return;
        applyAnalysis(map);
        markChunk(n, "done");
        if (pop.p != null && R.chunkOf[pop.p] === n) renderPop();
      })
      .catch(err => {
        if (R.data.id !== chId) return;
        markChunk(n, "error");
        if (!pump.warned) { pump.warned = true; toast(err.message, 6000); setTimeout(() => (pump.warned = false), 15000); }
        if (pop.p != null && R.chunkOf[pop.p] === n) renderPop(err.message);
      })
      .finally(() => { if (R.data.id === chId) { R.active--; pump(); } });
  }
}

function observeChunks() {
  const look = +S.lookahead || 2;
  R.obs = new IntersectionObserver(entries => {
    for (const e of entries) {
      if (!e.isIntersecting) continue;
      const n = R.chunkOf[+e.target.dataset.p];
      for (let k = 0; k <= look; k++) want(n + k);
    }
  }, { rootMargin: "0px 0px 600px 0px" });
  R.data.chunks.forEach(([a]) => { const ln = $(`.ln[data-p="${a}"]`); if (ln) R.obs.observe(ln); });
}

// Remember where we are.
let posTimer = null;
function savePos() {
  clearTimeout(posTimer);
  posTimer = setTimeout(() => {
    if ($("#reader").hidden || !R.book) return;
    const ln = $$("#text .ln").find(l => l.getBoundingClientRect().bottom > 80);
    const seg = ln ? +ln.dataset.p : 0;
    api(`/api/books/${R.book.id}/position`, { method: "POST", body: { chapter: R.chIdx, seg } }).catch(() => {});
  }, 700);
}
window.addEventListener("scroll", () => { savePos(); if (!pop.pinned) hidePop(); }, { passive: true });

// ---------- word popup ----------
const pop = { el: null, p: null, i: null, pinned: false, timer: null, hideTimer: null, answer: "" };
const dictCache = {};

$("#text").addEventListener("mouseover", e => {
  const w = e.target.closest(".w");
  if (!w || pop.pinned || e.buttons) return;
  clearTimeout(pop.hideTimer);
  clearTimeout(pop.timer);
  pop.timer = setTimeout(() => openPop(w), 90);
});
$("#text").addEventListener("mouseout", e => {
  const w = e.target.closest(".w");
  if (!w) return;
  clearTimeout(pop.timer);
  if (!pop.pinned) pop.hideTimer = setTimeout(() => hidePop(), 160);
});
$("#text").addEventListener("click", e => {
  const w = e.target.closest(".w");
  if (!w || !getSelection().isCollapsed) return;
  e.stopPropagation();
  if (pop.pinned && pop.el === w) { hidePop(true); return; }
  pop.pinned = false;
  openPop(w);
  pin();
});
$("#pop").addEventListener("mouseenter", () => clearTimeout(pop.hideTimer));
$("#pop").addEventListener("mouseleave", () => { if (!pop.pinned) pop.hideTimer = setTimeout(() => hidePop(), 200); });
$("#pop").addEventListener("click", e => e.stopPropagation());
document.addEventListener("click", () => { if (pop.pinned) hidePop(true); });
document.addEventListener("keydown", e => {
  if (e.key === "Escape") { hidePop(true); closeModal(); $("#selbar").hidden = true; }
  if ($("#reader").hidden || e.target.matches("input, textarea")) return;
  if (e.key === "t") { $("#optTrans").click(); }
  if (e.key === "c") { $("#optCases").click(); }
  if (e.key === "b") { toggleTopBookmark(); }
});

function openPop(w) {
  if (pop.el) pop.el.classList.remove("hl", "pinned");
  pop.el = w; pop.p = +w.dataset.p; pop.i = +w.dataset.i; pop.answer = "";
  w.classList.add("hl");
  const n = R.chunkOf[pop.p];
  if (R.state[n] !== "done") want(n, true);
  renderPop();
  lookupDict(w.textContent).then(() => { if (pop.el === w) renderPop(); });
}

function pin() {
  pop.pinned = true;
  pop.el.classList.add("pinned");
  renderPop();
}

function hidePop(force) {
  if (pop.pinned && !force) return;
  $("#pop").hidden = true;
  if (pop.el) pop.el.classList.remove("hl", "pinned");
  pop.el = null; pop.p = null; pop.pinned = false;
}

async function lookupDict(word) {
  const lang = R.data.lang;
  const key = lang + ":" + word;
  if (key in dictCache || lang !== "de") return;
  dictCache[key] = null;
  try { dictCache[key] = await api(`/api/lookup?lang=${lang}&w=${encodeURIComponent(word)}`); } catch { dictCache[key] = []; }
}

function bare(lemma) { return (lemma || "").replace(/^(der|die|das)\s+/i, "").replace(/^sich\s+/, ""); }

// Which dictionary parts of speech fit Claude's reading of the word (so "Ais" = Hades doesn't show "A-sharp").
const POS_FIT = {
  "noun": ["noun"], "proper noun": ["name", "proper noun"], "verb": ["verb"], "auxiliary verb": ["verb"],
  "participle": ["verb", "adj"], "adjective": ["adj", "verb"], "adverb": ["adv", "adj", "particle"],
  "pronoun": ["pron", "det", "article"], "article": ["article", "det", "pron"], "preposition": ["prep", "contraction"],
  "conjunction": ["conj", "adv"], "particle": ["particle", "adv", "intj"], "numeral": ["num"], "interjection": ["intj"],
};

function bestDict(word, a) {
  let entries = dictCache[R.data.lang + ":" + word] || [];
  if (!entries.length) return [];
  if (a?.pos && POS_FIT[a.pos]) entries = entries.filter(e => POS_FIT[a.pos].includes(e.pos));
  if (a?.lemma) {
    const l = bare(a.lemma).split(",")[0].trim().toLowerCase();
    const m = entries.filter(e => e.word.toLowerCase() === l);
    if (m.length) return m.slice(0, 2);
    if (a.pos === "proper noun") return [];
  }
  return entries.slice(0, 2);
}

// Claude's answers use a little Markdown: bold, italics, line breaks.
function md(t) {
  return esc(t).replace(/\*\*(.+?)\*\*/g, "<b>$1</b>").replace(/(^|[^*])\*([^*\n]+)\*/g, "$1<i>$2</i>");
}

function renderPop(error) {
  if (pop.el == null || !R.data) return;
  const seg = R.data.segs[pop.p];
  const an = R.data.analysis[seg.id];
  const a = an?.w?.[pop.i];
  const word = pop.el.textContent;
  const dict = bestDict(word, a);
  const state = R.state[R.chunkOf[pop.p]];
  let lemma = a?.lemma || dict[0]?.word || word;
  // Claude sometimes leaves the article off a German noun: take it from the dictionary.
  if (a && R.data.lang === "de" && a.pos === "noun" && !/^(der|die|das)\s/i.test(lemma)) {
    const d = dict.find(e => e.word === lemma && e.article);
    if (d) lemma = `${d.article} ${lemma}`;
  }
  let h = `<div class="p-head"><span class="p-lemma">${esc(lemma)}</span>`;
  if (bare(lemma).toLowerCase() !== word.toLowerCase()) h += `<span class="p-form">${esc(word)}</span>`;
  if (a?.pos) h += `<span class="chip">${esc(a.pos)}</span>`;
  if (a?.case) h += `<span class="chip c-${a.case}">${esc(CASE_NAME[a.case] || a.case)}</span>`;
  h += `</div>`;
  if (a) {
    if (a.grammar) h += `<div class="p-gram">${esc(a.grammar)}</div>`;
    if (a.gloss) h += `<div class="p-gloss">“${esc(a.gloss)}”</div>`;
    if (a.role) h += `<div class="p-role">${esc(a.role)}</div>`;
    if (a.note) h += `<div class="p-note">${esc(a.note)}</div>`;
  } else if (error || state === "error") {
    h += `<div class="p-wait err">${esc(error || "This passage couldn't be analyzed.")} <a href="#" id="pRetry">Try again</a></div>`;
  } else {
    h += MOBILE ? `<div class="p-wait">This passage isn't prepared yet. Prepare the book in Lector on your PC, then send the library to the phone.</div>`
      : `<div class="p-wait">Reading this passage… (a few seconds)</div>`;
  }
  if (dict.length) {
    h += `<div class="p-dict">` + dict.map(e =>
      `<div><span class="d-word">${esc(e.article ? e.article + " " : "")}${esc(e.word)}</span>` +
      `${e.forms_text ? ` <span class="d-forms">(${esc(e.forms_text)})</span>` : ""}: ${esc(e.short || e.meanings[0] || "")}</div>`).join("") + `</div>`;
  }
  if (an?.t && !S.translations) h += `<div class="p-line">${esc(an.t)}</div>`;
  const mk = pop.pinned && pop.el.dataset.mark && R.marks.find(m => m.id === +pop.el.dataset.mark);
  if (mk) h += `<div class="p-mark mk-${esc(mk.color || "yellow")}"><span>${mk.note ? md(mk.note) : "Highlighted"}</span>
    <a href="#" id="pNote">${mk.note ? "Edit note" : "Add note"}</a> · <a href="#" id="pUnmark">Remove highlight</a></div>`;
  if (pop.pinned) {
    h += `<div class="p-actions">` + (saved.has(lemma)
      ? `<button id="pSave" class="done" title="In your Words list (★ Words, top right)">✓ Saved</button>`
      : `<button id="pSave">★ Save word</button>`) + (MOBILE ? "" : `<button id="pAskBtn">Ask about this…</button>`) + `</div>`;
    h += `<div class="p-ask" id="pAsk" hidden><input type="text" id="pQ" placeholder="e.g. Why is this dative?"><button id="pQGo">Ask</button></div>`;
    if (pop.answer) h += `<div class="p-answer">${md(pop.answer)}</div>`;
  } else {
    h += `<div class="p-hint">Click the word to pin this, save it or ask a question.</div>`;
  }
  const el = $("#pop");
  el.innerHTML = h;
  el.className = pop.pinned ? "pinned" : "";
  el.hidden = false;
  place(el, pop.el);
  const retry = $("#pRetry");
  if (retry) retry.onclick = e => { e.preventDefault(); const n = R.chunkOf[pop.p]; R.state[n] = "pending"; want(n, true); renderPop(); };
  if (mk) {
    $("#pNote").onclick = e => { e.preventDefault(); hidePop(true); noteDialog(mk); };
    $("#pUnmark").onclick = async e => { e.preventDefault(); hidePop(true); await removeMark(mk); };
  }
  if (pop.pinned) {
    $("#pSave").onclick = () => saved.has(lemma) ? go("words") : saveWord(seg, word, a, lemma, dict);
    if (!MOBILE) $("#pAskBtn").onclick = () => { $("#pAsk").hidden = false; $("#pQ").focus(); };
    const ask = async () => {
      const q = $("#pQ").value.trim();
      if (!q) return;
      $("#pQGo").disabled = true; $("#pQGo").textContent = "…";
      try {
        const r = await api("/api/ask", { method: "POST", body: { seg_id: seg.id, word, question: q } });
        pop.answer = r.answer;
      } catch (err) { pop.answer = err.message; }
      renderPop();
    };
    $("#pQGo").onclick = ask;
    $("#pQ").onkeydown = e => { if (e.key === "Enter") ask(); };
  }
}

function place(el, w) {
  const r = w.getBoundingClientRect();
  const W = el.offsetWidth, H = el.offsetHeight;
  let x = Math.min(Math.max(10, r.left + r.width / 2 - W / 2), innerWidth - W - 10);
  let y = r.bottom + 8;
  if (y + H > innerHeight - 10) y = Math.max(60, r.top - H - 8);
  el.style.left = x + "px"; el.style.top = y + "px";
}

async function saveWord(seg, word, a, lemma, dict) {
  const line = seg.tokens.map(t => t[0]).join("").replace(/^\s*\[\d+\]\s*/, "");
  try {
    const r = await api("/api/vocab", { method: "POST", body: {
      book_id: R.book.id, lang: R.data.lang, word, lemma,
      info: { gloss: a?.gloss || "", grammar: a?.grammar || "", pos: a?.pos || "", case: a?.case || "",
              dict: dict[0] ? (dict[0].short || "") : "", translation: R.data.analysis[seg.id]?.t || "" },
      context: line } });
    saved.add(lemma);
    renderPop();
    if (!r.existing) toast(`Saved “${lemma}” to your Words.`);
  } catch (err) { toast(`Couldn't save: ${err.message}`, 5000); }
}


// ---------- marks: highlights, notes, bookmarks ----------
// A mark covers words from (sp, si) to (ep, ei): line position in the chapter and word number in that line.
const COLORS = ["yellow", "green", "blue", "pink"];
R.marks = [];
async function loadMarks(bookId) { try { R.marks = await api(`/api/books/${bookId}/marks`); } catch { R.marks = []; } }
const chMarks = () => (R.data ? R.marks.filter(m => m.chapter_id === R.data.id) : []);

function wordsOf(m) {
  const out = [];
  for (let p = m.sp; p <= m.ep; p++) {
    const ln = $(`.ln[data-p="${p}"]`);
    if (!ln) continue;
    for (const w of $$(".w", ln)) {
      const i = +w.dataset.i;
      if ((p === m.sp && i < m.si) || (p === m.ep && i > m.ei)) continue;
      out.push(w);
    }
  }
  return out;
}

function paintMarks() {
  $$("#text .mk").forEach(w => { w.classList.remove("mk", "mk-end", ...COLORS.map(c => "mk-" + c)); delete w.dataset.mark; });
  for (const m of chMarks()) {
    if (m.kind !== "highlight") continue;
    const ws = wordsOf(m);
    ws.forEach((w, k) => {
      w.classList.add("mk", "mk-" + (m.color || "yellow"));
      w.dataset.mark = m.id;
      if (k === ws.length - 1 || ws[k + 1].closest(".ln") !== w.closest(".ln")) w.classList.add("mk-end");
    });
  }
  layoutMargin();
}

// Notes sit as cards in the right margin beside their words; bookmarks as ribbons on the left.
function layoutMargin() {
  const mg = $("#margin");
  if (!R.data || $("#reader").hidden) return;
  const page = $("#page").getBoundingClientRect(), text = $("#text").getBoundingClientRect();
  const room = page.right - text.right - 40;
  const wide = room >= 140;
  let h = "";
  const notes = [];
  for (const m of chMarks()) {
    if (m.kind === "bookmark") {
      const ln = $(`.ln[data-p="${m.sp}"]`);
      const r = ln && ln.getClientRects()[0];
      if (!r) continue;
      h += `<button class="mbook" data-mark="${m.id}" title="Bookmark. Click to remove." style="top:${r.top - page.top + 2}px;left:${Math.max(2, text.left - page.left - 30)}px">🔖</button>`;
    } else if (m.note) {
      const w = wordsOf(m)[0];
      if (w) notes.push({ m, y: w.getBoundingClientRect().top - page.top });
    }
  }
  notes.sort((a, b) => a.y - b.y);
  for (const { m, y } of notes) {
    h += wide
      ? `<div class="mnote mk-${esc(m.color || "yellow")}" data-mark="${m.id}" title="Click to edit" style="top:${y}px;left:${text.right - page.left + 22}px;width:${Math.min(260, room)}px">${md(m.note)}</div>`
      : `<button class="mnote-i mk-${esc(m.color || "yellow")}" data-mark="${m.id}" title="${esc(m.note)}" style="top:${y}px;left:${text.right - page.left + 2}px">✎</button>`;
  }
  mg.innerHTML = h;
  let bottom = -1e9;   // push overlapping cards down
  for (const c of $$(".mnote", mg)) {
    const top = Math.max(parseFloat(c.style.top), bottom + 6);
    c.style.top = top + "px";
    bottom = top + c.offsetHeight;
  }
}
function layoutMarginSoon() { cancelAnimationFrame(layoutMarginSoon.f); layoutMarginSoon.f = requestAnimationFrame(layoutMargin); }
window.addEventListener("resize", layoutMarginSoon);
document.fonts?.ready.then(layoutMarginSoon);

$("#margin").addEventListener("click", e => {
  const el = e.target.closest("[data-mark]");
  if (!el) return;
  e.stopPropagation();
  const m = R.marks.find(x => x.id === +el.dataset.mark);
  if (!m) return;
  if (m.kind === "bookmark") removeMark(m); else noteDialog(m);
});
$("#margin").addEventListener("mouseover", e => {
  const el = e.target.closest(".mnote, .mnote-i");
  $$("#text .glow").forEach(w => w.classList.remove("glow"));
  if (el) $$(`#text .w[data-mark="${el.dataset.mark}"]`).forEach(w => w.classList.add("glow"));
});
$("#margin").addEventListener("mouseleave", () => $$("#text .glow").forEach(w => w.classList.remove("glow")));

async function addMark(body) {
  const m = await api("/api/marks", { method: "POST", body: { book_id: R.book.id, chapter_id: R.data.id, ...body } });
  const ch = R.book.chapters[R.chIdx];
  if (!R.marks.some(x => x.id === m.id)) R.marks.push({ ...m, ch_idx: ch.idx, ch_title: ch.title });
  paintMarks();
  return R.marks.find(x => x.id === m.id);
}

async function removeMark(m) {
  await api(`/api/marks/${m.id}`, { method: "DELETE" });
  R.marks = R.marks.filter(x => x.id !== m.id);
  paintMarks();
  toast(m.kind === "bookmark" ? "Bookmark removed." : "Highlight removed.");
}

function noteDialog(m) {
  modal(`<h2>Note</h2>
    <blockquote class="quote">${esc(m.quote)}</blockquote>
    <div class="field"><textarea id="nText" placeholder="Your note…" style="min-height:120px;font-family:var(--sans)">${esc(m.note)}</textarea></div>
    <div class="field"><div class="row">${COLORS.map(c => `<button class="sw ${c === (m.color || "yellow") ? "on" : ""}" data-color="${c}" title="${c}"></button>`).join("")}</div></div>
    <div class="actions" style="justify-content:space-between">
      <button id="nDel">Remove highlight</button>
      <span><button data-close>Cancel</button> <button class="primary" id="nSave">Save</button></span>
    </div>`);
  let color = m.color || "yellow";
  $$("#sheet .sw").forEach(b => (b.onclick = () => { color = b.dataset.color; $$("#sheet .sw").forEach(x => x.classList.toggle("on", x === b)); }));
  $("#nSave").onclick = async () => {
    const r = await api(`/api/marks/${m.id}`, { method: "PATCH", body: { note: $("#nText").value, color } });
    Object.assign(m, { note: r.note, color: r.color });
    closeModal(); paintMarks();
  };
  $("#nDel").onclick = async () => { closeModal(); await removeMark(m); };
  setTimeout(() => $("#nText").focus(), 0);
}

// Selecting text in the reader brings up a small bar: highlight colors, note, bookmark.
function selectedWords() {
  const sel = getSelection();
  if (!sel.rangeCount || sel.isCollapsed || !R.data) return null;
  const r = sel.getRangeAt(0);
  if (!$("#text").contains(r.commonAncestorContainer)) return null;
  // a drag that stops at the very start of a word (or starts at the very end of one) doesn't take that word
  const ws = $$("#text .w").filter(w => r.intersectsNode(w) &&
    !(r.endContainer === w.firstChild && r.endOffset === 0) &&
    !(r.startContainer === w.firstChild && r.startOffset === w.firstChild.length));
  return ws.length ? { ws, rect: r.getBoundingClientRect() } : null;
}
function showSelbar() {
  const s = selectedWords(), bar = $("#selbar");
  if (!s) { bar.hidden = true; return; }
  hidePop(true);
  bar.hidden = false;
  $('#selbar [data-act="clear"]').hidden = !s.ws.some(w => w.dataset.mark);
  const x = Math.min(Math.max(10, s.rect.left + s.rect.width / 2 - bar.offsetWidth / 2), innerWidth - bar.offsetWidth - 10);
  // on a touch screen Android's own Copy/Share bar sits above the selection: go below it
  const below = matchMedia("(pointer: coarse)").matches;
  let y = below ? s.rect.bottom + 30 : s.rect.top - bar.offsetHeight - 8;
  if (below ? y + bar.offsetHeight > innerHeight - 10 : y < 60) y = below ? s.rect.top - bar.offsetHeight - 50 : s.rect.bottom + 8;
  bar.style.left = x + "px"; bar.style.top = y + "px";
}
$("#text").addEventListener("mouseup", () => setTimeout(showSelbar, 0));
// On a touch screen a selection comes from a long press and its handles: show the bar once it settles.
if (matchMedia("(pointer: coarse)").matches) {
  document.addEventListener("selectionchange", () => {
    clearTimeout(showSelbar.t);
    if (!getSelection().isCollapsed) showSelbar.t = setTimeout(showSelbar, 450);
  });
}
document.addEventListener("selectionchange", () => { if (getSelection().isCollapsed) $("#selbar").hidden = true; });
window.addEventListener("scroll", () => ($("#selbar").hidden = true), { passive: true });
$("#selbar").addEventListener("mousedown", e => e.preventDefault());   // keep the selection while clicking
$("#selbar").addEventListener("click", async e => {
  const b = e.target.closest("button");
  const s = selectedWords();
  if (!b || !s) return;
  e.stopPropagation();
  const first = s.ws[0], last = s.ws[s.ws.length - 1];
  const span = { sp: +first.dataset.p, si: +first.dataset.i, ep: +last.dataset.p, ei: +last.dataset.i };
  const quote = spanText(span);
  const act = b.dataset.act;
  getSelection().removeAllRanges();
  $("#selbar").hidden = true;
  try {
    if (b.dataset.color) await addMark({ kind: "highlight", color: b.dataset.color, quote, ...span });
    else if (act === "note") noteDialog(await addMark({ kind: "highlight", color: "yellow", quote, ...span }));
    else if (act === "bookmark") { await addMark({ kind: "bookmark", sp: span.sp, quote: lineText(span.sp) }); toast("Bookmarked. Find it under 🔖 Marks."); }
    else if (act === "clear") {
      for (const id of new Set(s.ws.map(w => w.dataset.mark).filter(Boolean))) {
        await api(`/api/marks/${id}`, { method: "DELETE" });
        R.marks = R.marks.filter(x => x.id !== +id);
      }
      paintMarks();
    }
  } catch (err) { toast(`Couldn't save: ${err.message}`, 5000); }
});

// The marked words as whole words, with the punctuation between them.
function spanText({ sp, si, ep, ei }) {
  const parts = [];
  for (let p = sp; p <= ep; p++) {
    const toks = R.data.segs[p].tokens;
    let a = p === sp ? toks.findIndex(t => t[1] === si) : 0;
    let b = p === ep ? toks.findIndex(t => t[1] === ei) : toks.length - 1;
    if (a < 0) a = 0;
    if (b < 0) b = toks.length - 1;
    parts.push(toks.slice(a, b + 1).map(t => t[0]).join("").replace(/^\s*\[\d+\]\s*/, ""));
  }
  return parts.join(" ").replace(/\s+/g, " ").trim().slice(0, 600);
}

function lineText(p) {
  return R.data.segs[p].tokens.map(t => t[0]).join("").replace(/^\s*\[\d+\]\s*/, "").slice(0, 300);
}

function topLine() {
  const ln = $$("#text .ln").find(l => l.getBoundingClientRect().bottom > 90);
  return ln ? +ln.dataset.p : 0;
}
async function toggleTopBookmark() {
  const p = topLine();
  const old = chMarks().find(m => m.kind === "bookmark" && m.sp === p);
  if (old) return removeMark(old);
  await addMark({ kind: "bookmark", sp: p, quote: lineText(p) });
  toast("Bookmarked the top line. Press B again to remove.");
}

// The list of everything marked in this book.
$("#marksBtn").onclick = marksDialog;
function marksDialog() {
  const ms = R.marks;
  const icon = m => (m.kind === "bookmark" ? "🔖" : m.note ? "✎" : "");
  let h = `<h2>Marks in this book</h2>`;
  if (!ms.length) h += `<p class="muted">Nothing yet. Select some words while reading to highlight them, add a note or set a bookmark. Press <b>B</b> to bookmark the line at the top of the screen.</p>`;
  let last = null;
  for (const m of ms) {
    if (m.ch_idx !== last) { h += `<h3 class="mk-ch">${esc(m.ch_title)}</h3>`; last = m.ch_idx; }
    h += `<div class="mk-row" data-jump="${m.id}"><span class="mk-dot ${m.kind === "highlight" ? "mk-" + esc(m.color || "yellow") : ""}">${icon(m)}</span>
      <div><div class="quote">${esc(m.quote)}</div>${m.note ? `<div class="mk-note">${md(m.note)}</div>` : ""}</div>
      <button class="ghost" data-delmark="${m.id}" title="Remove">✕</button></div>`;
  }
  h += `<div class="actions" style="justify-content:space-between"><button id="bmHere">🔖 Bookmark this spot</button><button data-close>Close</button></div>`;
  modal(h);
  $("#bmHere").onclick = async () => { closeModal(); await toggleTopBookmark(); };
}
$("#sheet").addEventListener("click", async e => {
  const del = e.target.closest("[data-delmark]");
  if (del) {
    e.stopPropagation();
    const m = R.marks.find(x => x.id === +del.dataset.delmark);
    await api(`/api/marks/${m.id}`, { method: "DELETE" });
    R.marks = R.marks.filter(x => x !== m);
    paintMarks(); marksDialog();
    return;
  }
  const row = e.target.closest("[data-jump]");
  if (row) jumpTo(R.marks.find(x => x.id === +row.dataset.jump));
});

async function jumpTo(m) {
  closeModal();
  if (m.ch_idx !== R.chIdx) await openChapter(m.ch_idx, 0);
  const ln = $(`.ln[data-p="${m.sp}"]`);
  if (!ln) return;
  ln.scrollIntoView({ block: "center" });
  const ws = m.kind === "highlight" ? wordsOf(m) : $$(".w", ln);
  ws.forEach(w => w.classList.add("flash"));
  setTimeout(() => ws.forEach(w => w.classList.remove("flash")), 1600);
}

// ---------- reader options ----------
function applyView() {
  document.body.classList.toggle("dark", S.theme === "dark");
  document.documentElement.style.setProperty("--fs", (S.font_size || 21) + "px");
  layoutMarginSoon();
  $("#reader").classList.toggle("cases", !!S.case_colors);
  $("#optCases").checked = !!S.case_colors;
  $("#optTrans").checked = !!S.translations;
  $("#text").classList.toggle("showtrans", !!S.translations);
}
async function setOpt(values) {
  Object.assign(S, values);
  applyView();
  await api("/api/settings", { method: "POST", body: values }).catch(() => {});
}
$("#optCases").onchange = e => setOpt({ case_colors: e.target.checked });
$("#optTrans").onchange = e => setOpt({ translations: e.target.checked });
$("#fontUp").onclick = () => setOpt({ font_size: Math.min(34, (S.font_size || 21) + 1) });
$("#fontDown").onclick = () => setOpt({ font_size: Math.max(14, (S.font_size || 21) - 1) });

// ---------- preparing ahead of time ----------
$("#prepBtn").onclick = prepareDialog;
async function prepareDialog() {
  const bookId = R.book.id, ch = R.chapter;
  const draw = async () => {
    const [chs, all] = await Promise.all([api(`/api/books/${bookId}/prepare?chapter=${ch.id}`), api(`/api/books/${bookId}/prepare`)]);
    const live = all.live, batches = all.batches;
    const pct = all.lines ? Math.round(100 * all.analyzed / all.lines) : 0;
    const money = x => (x < 0.01 ? "under 1¢" : `about $${x.toFixed(2)}`);
    let h = `<h2>Prepare ahead of time</h2>
      <p class="muted">Lector analyzes passages as you reach them, which takes a few seconds each. Preparing ahead makes every word answer instantly. ${pct}% of this book is ready.</p>`;
    h += `<div class="prep-opt"><div class="row"><div><b>${esc(ch.title)} now</b><div class="muted">${chs.estimate.words.toLocaleString()} words left · ${money(chs.estimate.cost)} · a few minutes</div></div>
      <button class="primary" id="prepCh" ${chs.estimate.chunks && !live?.running ? "" : "disabled"}>${chs.estimate.chunks ? "Prepare" : "Ready ✓"}</button></div></div>`;
    h += `<div class="prep-opt"><div class="row"><div><b>Whole book, as a batch</b><div class="muted">${all.estimate.words.toLocaleString()} words left · ${money(all.estimate.batch_cost)} (half price) · usually within an hour, keeps going after you close Lector</div></div>
      <button id="prepBook" ${all.estimate.chunks ? "" : "disabled"}>${all.estimate.chunks ? "Start batch" : "Ready ✓"}</button></div></div>`;
    if (live && (live.running || live.done)) {
      h += `<p>${live.running ? "Preparing" : "Prepared"} ${live.done} of ${live.total} passages${live.errors ? ` · ${live.errors} failed (${esc(live.last_error)})` : ""}
        ${live.running ? ` <button id="prepStop" class="ghost">Stop</button>` : ""}</p>`;
    }
    for (const b of batches) {
      h += `<p class="muted">Batch from ${esc(b.created)}: ${b.status === "done" ? `finished, ${b.saved} passages saved${b.errors ? `, ${b.errors} failed` : ""}` : `${esc(b.status)} (${b.saved || 0} of ${b.count})`}</p>`;
    }
    h += `<p class="muted" style="font-size:13px">Quality setting: ${esc(S.quality || "fast")} (Settings). Estimates are rough.</p><div class="actions"><button data-close>Close</button></div>`;
    $("#sheet").innerHTML = h;
    const pc = $("#prepCh"), pb = $("#prepBook"), ps = $("#prepStop");
    if (pc) pc.onclick = async () => { await api(`/api/books/${bookId}/prepare`, { method: "POST", body: { mode: "live", chapter: ch.id } }).catch(e => toast(e.message)); draw(); };
    if (pb) pb.onclick = async () => {
      if (!confirm(`Start a batch for the whole book (${money(all.estimate.batch_cost)})?`)) return;
      pb.disabled = true; pb.textContent = "Sending…";
      await api(`/api/books/${bookId}/prepare`, { method: "POST", body: { mode: "batch" } }).then(() => toast("Batch started.")).catch(e => toast(e.message, 6000));
      draw();
    };
    if (ps) ps.onclick = async () => { await api(`/api/books/${bookId}/prepare/stop`, { method: "POST" }); draw(); };
  };
  modal(`<p class="muted">Checking…</p>`);
  await draw();
  modal.poll = setInterval(async () => {
    if ($("#modal").hidden) return clearInterval(modal.poll);
    await draw();
    refreshChapterAnalysis();
  }, 4000);
}

async function refreshChapterAnalysis() {
  if (!R.data) return;
  const d = await api(`/api/chapters/${R.data.id}`);
  if (d.id !== R.data.id) return;
  const fresh = {};
  for (const [k, v] of Object.entries(d.analysis)) if (!R.data.analysis[k]) fresh[k] = v;
  if (!Object.keys(fresh).length) return;
  applyAnalysis(fresh);
  R.data.chunks.forEach(([a, b], n) => {
    if (R.state[n] !== "done" && R.data.segs.slice(a, b + 1).every(s => R.data.analysis[s.id])) markChunk(n, "done");
  });
}

// ---------- saved words ----------
async function loadWords() {
  const words = await api("/api/vocab");
  if (!words.length) {
    $("#wordlist").innerHTML = `<div class="empty">No saved words yet. While reading, click a word and choose ★ Save word.</div>`;
    return;
  }
  $("#wordlist").innerHTML = `<table><tr><th>Word</th><th>Meaning</th><th>Grammar</th><th>Where</th><th></th></tr>` +
    words.map(v => `<tr><td><b>${esc(v.lemma)}</b>${bare(v.lemma).toLowerCase() !== v.word.toLowerCase() ? `<div class="muted">${esc(v.word)}</div>` : ""}</td>
      <td>${esc(v.info.gloss || v.info.dict || "")}${v.info.dict && v.info.gloss ? `<div class="muted">${esc(v.info.dict)}</div>` : ""}</td>
      <td class="muted">${esc(v.info.grammar || v.info.pos || "")}</td>
      <td><div class="ctx">${esc(v.context)}</div><div class="muted" style="font-size:12px">${esc(v.book || "")}</div></td>
      <td><button class="ghost" data-del="${v.id}" title="Remove">✕</button></td></tr>`).join("") + `</table>`;
}
$("#wordlist").addEventListener("click", async e => {
  const b = e.target.closest("[data-del]");
  if (!b) return;
  await api(`/api/vocab/${b.dataset.del}`, { method: "DELETE" });
  loadWords();
});

// ---------- settings ----------
const when = t => (t ? new Date(t).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "never");

async function loadSettings() {
  S = await api("/api/settings");
  if (MOBILE) return loadPhoneSettings();
  const q = S.quality || "fast";
  $("#settings").innerHTML = `<h1>Settings</h1><p class="muted">Lector ${esc(S.version)}</p>
    <div class="card"><h2>Claude API key</h2>
      <p class="muted">${S.has_key ? `A key is saved (ending ${esc(S.key_hint)}). Paste a new one to replace it.` : "Lector needs a Claude API key to analyze passages. Get one at console.anthropic.com."}</p>
      <div class="row"><input type="password" id="sKey" placeholder="sk-ant-…" style="flex:1"><button id="sKeySave">Save key</button></div></div>
    <div class="card"><h2>Analysis quality</h2>
      <div class="choice">
        <label><input type="radio" name="sQ" value="fast" ${q === "fast" ? "checked" : ""}>Fast<small>Claude Haiku. Quick and very cheap, occasionally wrong on tricky syntax. ~$8 for the whole Ilias.</small></label>
        <label><input type="radio" name="sQ" value="careful" ${q === "careful" ? "checked" : ""}>Careful<small>Claude Haiku thinking longer. About twice as slow and twice the cost.</small></label>
        <label><input type="radio" name="sQ" value="best" ${q === "best" ? "checked" : ""}>Best<small>Claude Sonnet. Most accurate, ~40× the cost of Fast.</small></label>
      </div><p class="muted" style="font-size:13px;margin-bottom:0">Passages already analyzed keep their analysis.</p></div>
    <div class="card"><h2>Look</h2><div class="row">
      <div class="choice" style="flex:1">
        <label><input type="radio" name="sTheme" value="paper" ${S.theme !== "dark" ? "checked" : ""}>Paper</label>
        <label><input type="radio" name="sTheme" value="dark" ${S.theme === "dark" ? "checked" : ""}>Dark</label></div></div></div>
    <div class="card" data-no-i18n><h2>Language / Dil</h2><div class="choice">
        <label><input type="radio" name="sLang" value="en" ${S.language !== "tr" ? "checked" : ""}>English</label>
        <label><input type="radio" name="sLang" value="tr" ${S.language === "tr" ? "checked" : ""}>Türkçe</label></div></div>
    ${S.platform === "win32" ? `<div class="card" id="phoneCard"><h2>Phone</h2><p class="muted">Checking…</p></div>` : ""}
    <div class="card"><h2>Spending</h2><p>This month: <b>$${S.spent.month.toFixed(2)}</b> · all time: $${S.spent.total.toFixed(2)}</p>
      <p class="muted" style="margin-bottom:0">Charged by Anthropic to the account of your API key.</p></div>
    <div class="card"><h2>Sources</h2><p class="muted" style="margin:0">The offline German dictionary comes from Wiktionary (via kaikki.org) and word frequencies from hermitdave/FrequencyWords, both CC BY-SA 4.0. Texts you import keep their own licenses; Zeno.org texts are public domain.</p></div>`;
  $("#sKeySave").onclick = async () => {
    const k = $("#sKey").value.trim();
    if (!k) return;
    S = await api("/api/settings", { method: "POST", body: { api_key: k } });
    toast("Key saved."); loadSettings();
  };
  $$("input[name=sQ]").forEach(r => (r.onchange = () => setOpt({ quality: r.value })));
  $$("input[name=sTheme]").forEach(r => (r.onchange = () => setOpt({ theme: r.value })));
  $$("input[name=sLang]").forEach(r => (r.onchange = async () => { await setOpt({ language: r.value }); window.I18N ? I18N.set(r.value) : location.reload(); }));
  if (S.platform === "win32") phoneCard();
}

// PC: the library copy for the phone, and the sync of words, marks and places (through Cross Device).
async function phoneCard() {
  const st = await api("/api/phone").catch(() => ({}));
  const card = $("#phoneCard");
  if (!card) return;
  card.innerHTML = `<h2>Phone</h2>` + (st.found
    ? `<p class="muted">Lector on your phone reads its library from Documents/Lector, which Windows reaches through Cross Device. Your saved words, highlights, notes, bookmarks and reading places sync both ways by themselves, about once a minute while both apps are open.</p>
       <p>Library last sent: <b>${when(st.sent)}</b></p>
       <div class="row"><button class="primary" id="phSend">Send library to phone</button><button id="phSync">Sync now</button></div>
       <p class="muted" style="font-size:13px;margin-bottom:0">Send the library again after adding books or preparing more, so the phone gets them. About 240 MB; it can take a few minutes over the air.</p>`
    : `<p class="muted" style="margin:0">Lector can't see your phone. Turn on Windows Settings › Bluetooth &amp; devices › Mobile devices, and allow access to the phone's files (Cross Device).</p>`);
  if (!st.found) return;
  $("#phSync").onclick = async () => {
    const r = await api("/api/phone/sync", { method: "POST" }).catch(e => ({ error: e.message }));
    toast(r.error || `Synced${r.merged ? `: ${r.merged} changes from the phone` : ""}.`);
  };
  $("#phSend").onclick = async () => {
    const b = $("#phSend");
    b.disabled = true;
    try {
      const { job } = await api("/api/phone/send", { method: "POST" });
      for (;;) {
        await new Promise(r => setTimeout(r, 1000));
        const j = await api(`/api/jobs/${job}`);
        b.textContent = j.status || "Working…";
        if (j.error) throw new Error(j.error);
        if (j.done) break;
      }
      toast("Library sent. Open Lector on the phone to load it.");
    } catch (err) { toast(err.message, 6000); }
    phoneCard();
  };
}

// Phone: no key or spending here; how the library and your data get to and from the PC.
async function loadPhoneSettings() {
  const st = await api("/api/phone");
  $("#settings").innerHTML = `<h1>Settings</h1><p class="muted">Lector ${esc(S.version)}</p>
    <div class="card"><h2>Look</h2>
      <div class="choice"><label><input type="radio" name="sTheme" value="paper" ${S.theme !== "dark" ? "checked" : ""}>Paper</label>
        <label><input type="radio" name="sTheme" value="dark" ${S.theme === "dark" ? "checked" : ""}>Dark</label></div></div>
    <div class="card"><h2>Sync with your PC</h2>
      ${st.files ? "" : `<p class="err">Lector needs <b>All files access</b> to read the library in Documents/Lector. Allow it in Android Settings › Apps › Lector › Permissions, then come back.</p>`}
      <p class="muted">The library comes from Lector on your PC (Settings › Phone › Send library to phone). Your saved words, highlights, notes, bookmarks and reading places sync both ways through Documents/Lector, which the PC reaches over Cross Device.</p>
      <p>Library from the PC: <b>${when(st.library_at)}</b><br>Last change from the PC: <b>${when(st.pc_at)}</b><br>Last sent to the PC: <b>${when(st.synced_at)}</b></p>
      <button class="primary" id="phSync">Sync now</button></div>
    <div class="card"><h2>Sources</h2><p class="muted" style="margin:0">The offline German dictionary comes from Wiktionary (via kaikki.org), CC BY-SA 4.0. Word analyses were prepared by Claude on your PC.</p></div>`;
  $$("input[name=sTheme]").forEach(r => (r.onchange = () => setOpt({ theme: r.value })));
  $("#phSync").onclick = async () => {
    const r = await api("/api/sync", { method: "POST" });
    toast(r.changed ? "Synced: the PC's changes are in." : "Synced.");
    loadSettings();
  };
}

// Phone: the Back button closes what's open, then leaves the reader; false lets Android close the app.
window.lectorBack = () => {
  if (!$("#modal").hidden) { closeModal(); return true; }
  if (!$("#pop").hidden) { hidePop(true); return true; }
  if (!$("#selbar").hidden) { getSelection().removeAllRanges(); $("#selbar").hidden = true; return true; }
  if (!$("#toc").hidden && matchMedia("(max-width: 720px)").matches) { $("#toc").hidden = true; return true; }
  if ($("#library").hidden) { go("library"); return true; }
  return false;
};
// Phone: coming back to the app may bring a new library or the PC's changes.
window.onLectorResume = async changed => {
  if (!changed) return;
  if (!$("#library").hidden) loadLibrary();
  else if (R.book && !$("#reader").hidden) { await loadMarks(R.book.id); loadSaved(R.book.id); paintMarks(); }
};

// ---------- start ----------
(async function start() {
  S = await api("/api/settings");
  window.I18N?.sync(S.language);   // Turkish interface when settings.language is "tr" (static/i18n.js)
  applyView();
  if (MOBILE) $("#library .libhead p").textContent = "Tap any word to see what it is and what it means here. Long-press to highlight, add a note or bookmark.";
  const h = location.hash.slice(1);
  if (h === "words" || h === "settings") go(h); else go("library");
})();
