// Lector's interface language (English / Turkish).
//
// The app is written in English. When the "language" setting is "tr", every piece of English interface text
// that appears on screen (the static page, anything app.js renders later, toasts, tooltips, placeholders,
// confirm boxes) is swapped for its Turkish version from i18n-tr.js. A MutationObserver catches text as it is
// added, so app.js needs no changes beyond telling us the setting (I18N.sync) and the language picker.
//
// Dictionary keys are the English text exactly as it appears in one text node (whitespace collapsed).
// "{}" in a key matches any text; the translation puts it back with {1}, {2}, ... in any order.
// Text without an entry stays English, so a missing translation never breaks anything.
// Book text, German/Latin words and Claude's analyses are never touched (see SKIP).
"use strict";

(function () {
  const DICTS = { tr: window.LECTOR_TR || {} };
  const KEY = "lector_lang";
  const ATTRS = ["title", "placeholder", "aria-label"];
  // Never translate the book, the analysis on the word card, things the reader typed, or book titles.
  const SKIP = [
    "script", "style", "textarea", "input", "[contenteditable]", "[data-no-i18n]",
    "#text", "#rBook", "#rChapter", "#toc span", "#chapnav", ".book .t", ".book .a",
    ".p-lemma", ".p-form", ".p-gram", ".p-gloss", ".p-role", ".p-note", ".p-line", ".p-answer", ".p-dict",
    ".quote", ".mk-note", ".mk-ch", ".mnote", "#wordlist td",
  ].join(", ");
  // An element's own tooltip/placeholder is interface text even inside skipped areas, except a note's tooltip.
  const SKIP_ATTRS = "[data-no-i18n], .mnote-i, #text";

  const stored = () => { try { return localStorage.getItem(KEY); } catch { return null; } };
  const store = l => { try { localStorage.setItem(KEY, l); } catch { /* storage unavailable */ } };

  let lang = "en", dict = null, observer = null;
  const exact = new Map(), patterns = [];
  const norm = s => s.replace(/\s+/g, " ").trim();

  function load(l) {
    dict = DICTS[l];
    for (const [k, v] of Object.entries(dict)) {
      const key = norm(k);
      if (!key.includes("{}")) { exact.set(key, v); continue; }
      const re = key.split("{}").map(p => p.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("(.*?)");
      patterns.push([new RegExp("^" + re + "$", "s"), v, key.replace(/\{\}/g, "").length]);
    }
    patterns.sort((a, b) => b[2] - a[2]);   // most specific (most literal text) first
  }

  /** Translate one string. Returns it unchanged when there's no entry or the UI is English. */
  function t(s) {
    if (!dict || s == null) return s;
    const str = String(s);
    const core = norm(str);
    if (!core || !/[A-Za-z]/.test(core)) return str;
    let out = exact.get(core);
    if (out === undefined) {
      for (const [re, v] of patterns) {
        const m = core.match(re);
        if (m) { out = v.replace(/\{(\d)\}/g, (_, i) => t(m[+i] ?? "")); break; }
      }
    }
    if (out === undefined) return str;
    const lead = str.match(/^\s*/)[0], trail = str.match(/\s*$/)[0];
    return lead + out + trail;
  }

  const skip = el => el && el.closest && el.closest(SKIP);

  function doText(node) {
    if (skip(node.parentElement)) return;
    const v = t(node.nodeValue);
    if (v !== node.nodeValue) node.nodeValue = v;
  }

  // German/Latin shown inside the Turkish page: no Turkish casing rules (CSS uppercase would turn "ist" into "İST").
  const FOREIGN = ".mk-ch, #text, .quote, .mnote, .mk-note, #rBook, #rChapter, #toc, #chapnav, .book .t, .book .a, " +
    ".p-lemma, .p-form, .p-dict, #wordlist td";

  function doAttrs(el) {
    if (!el.hasAttribute("lang") && el.matches(FOREIGN)) el.setAttribute("lang", "");
    if (el.closest(SKIP_ATTRS)) return;
    for (const a of ATTRS) {
      const v = el.getAttribute(a);
      if (v) { const n = t(v); if (n !== v) el.setAttribute(a, n); }
    }
  }

  function walk(root) {
    if (root.nodeType === 3) return doText(root);
    if (root.nodeType !== 1) return;
    doAttrs(root);
    const it = document.createTreeWalker(root, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
    for (let n = it.nextNode(); n; n = it.nextNode()) {
      if (n.nodeType === 3) doText(n); else doAttrs(n);
    }
  }

  function activate(l) {
    if (lang === l || !DICTS[l]) return;
    lang = l;
    load(l);
    document.documentElement.lang = l;
    // Dates follow the interface language too.
    const loc = { tr: "tr-TR" }[l];
    for (const fn of ["toLocaleDateString", "toLocaleTimeString", "toLocaleString"]) {
      const orig = Date.prototype[fn];
      Date.prototype[fn] = function (x, o) { return orig.call(this, x == null || (Array.isArray(x) && !x.length) ? loc : x, o); };
    }
    const numLoc = Number.prototype.toLocaleString;
    Number.prototype.toLocaleString = function (x, o) { return numLoc.call(this, x == null ? loc : x, o); };
    const conf = window.confirm, al = window.alert;
    window.confirm = m => conf.call(window, t(m));
    window.alert = m => al.call(window, t(m));
    const start = () => {
      walk(document.body);
      document.title = t(document.title);
      observer = new MutationObserver(muts => {
        for (const m of muts) {
          if (m.type === "characterData") doText(m.target);
          else if (m.type === "attributes") doAttrs(m.target);
          else m.addedNodes.forEach(walk);
        }
      });
      observer.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true, attributeFilter: ATTRS });
    };
    if (document.body) start(); else document.addEventListener("DOMContentLoaded", start);
  }

  // Start in the language used last time (no English flash); app.js confirms it with the server's setting.
  if (DICTS[stored()]) activate(stored());

  window.I18N = {
    t,
    get lang() { return lang; },
    /** Called with settings.language once settings load: the server's setting wins. */
    sync(serverLang) {
      const l = DICTS[serverLang] ? serverLang : "en";
      store(l);
      if (l === lang) return;
      if (lang === "en") activate(l);       // English -> Turkish: translate in place
      else location.reload();               // back to English: redraw from scratch
    },
    /** Switch language (already saved on the server) and redraw. */
    set(l) { store(DICTS[l] ? l : "en"); location.reload(); },
  };
})();
