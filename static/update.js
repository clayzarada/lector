// Small notices in the corner: "a newer Lector is out" (GET /api/update) and, on a new Turkish install, the
// starter library being downloaded (GET /api/starter). Self-contained: only needs to be loaded after app.js.
(() => {
  const TR = {
    newer: v => `Lector ${v} çıktı.`, get: "İndir", close: "Kapat",
    done: n => `Başlangıç kütüphanesi hazır: ${n} kitap eklendi.`,
  };
  const EN = {
    newer: v => `Lector ${v} is out.`, get: "Download", close: "Close",
    done: n => `Starter library ready: ${n} book${n === 1 ? "" : "s"} added.`,
  };
  let L = EN;

  const get = async url => {
    const r = await fetch(url, { cache: "no-store" });
    if (!r.ok) throw new Error(r.status);
    return r.json();
  };

  function box(id) {
    let el = document.getElementById(id);
    if (!el) {
      el = document.createElement("div");
      el.id = id;
      el.setAttribute("role", "status");
      el.style.cssText = "max-width:360px;display:flex;" +
        "gap:10px;align-items:center;padding:10px 12px 10px 14px;border-radius:10px;font:14px/1.4 var(--sans);" +
        "background:var(--panel);color:var(--ink);border:1px solid var(--line);box-shadow:var(--shadow)";
      let stack = document.getElementById("noticeStack");
      if (!stack) {  // several notices stack upwards instead of covering each other
        stack = document.createElement("div");
        stack.id = "noticeStack";
        stack.style.cssText = "position:fixed;right:18px;bottom:18px;z-index:9999;display:flex;flex-direction:column;gap:8px;align-items:flex-end";
        document.body.appendChild(stack);
      }
      stack.appendChild(el);
    }
    return el;
  }

  function closeBtn(el, onClose) {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = "×";
    b.title = L.close;
    b.setAttribute("aria-label", L.close);
    b.style.cssText = "border:0;background:none;color:var(--muted);font-size:20px;line-height:1;cursor:pointer;padding:0 2px";
    b.onclick = () => { el.remove(); onClose && onClose(); };
    return b;
  }

  function openExternal(e, url) {
    // The Mac app's window opens links through its bridge (launch_mac.py); a browser just follows the link.
    const api = window.pywebview && window.pywebview.api;
    if (api && api.open_url) { e.preventDefault(); api.open_url(url); }
  }

  async function checkUpdate() {
    let u;
    try { u = await get("/api/update"); } catch { return; }
    if (!u || !u.newer || !u.latest) return;
    const key = "lector-update-dismissed";
    if (localStorage.getItem(key) === u.latest) return;
    const el = box("updateNotice");
    el.textContent = "";
    const msg = document.createElement("span");
    msg.textContent = L.newer(u.latest);
    const a = document.createElement("a");
    a.href = u.url; a.target = "_blank"; a.rel = "noopener";
    a.textContent = L.get;
    a.style.cssText = "color:var(--accent);font-weight:600;text-decoration:none;white-space:nowrap";
    a.onclick = e => openExternal(e, u.url);
    el.append(msg, a, closeBtn(el, () => localStorage.setItem(key, u.latest)));
  }

  async function watchStarter() {
    let s, shown = false, idle = 0;
    for (;;) {
      try { s = await get("/api/starter"); } catch { return; }
      if (!s) return;
      if (s.running || !s.done) {
        const el = box("starterNotice");
        el.textContent = s.status || "…";
        shown = true;
      } else {
        // nothing downloading yet: the check starts with the app, so give it a few seconds before giving up
        if (!shown && !s.error) { if (++idle > 8) return; await new Promise(r => setTimeout(r, 1000)); continue; }
        const el = box("starterNotice");
        el.textContent = "";
        const msg = document.createElement("span");
        msg.textContent = s.error ? s.error : (s.books ? L.done(s.books) : (s.status || L.done(0)));
        if (s.error) msg.style.color = "var(--acc)";
        el.append(msg, closeBtn(el));
        if (!s.error) {
          setTimeout(() => el.remove(), 8000);
          const lib = document.getElementById("library");
          if (typeof window.loadLibrary === "function" && (!lib || !lib.hidden)) window.loadLibrary();
        }
        return;
      }
      await new Promise(r => setTimeout(r, 1000));
    }
  }

  async function start() {
    try { if ((await get("/api/settings")).language === "tr") L = TR; } catch {}
    watchStarter();
    setTimeout(checkUpdate, 3000);  // after the page has settled
  }

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
