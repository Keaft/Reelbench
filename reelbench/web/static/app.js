/* Reelbench web UI - plain JS, no build step. */
"use strict";

// ---------------------------------------------------------------- helpers
const $ = (sel, root = document) => root.querySelector(sel);

function h(tag, attrs = {}, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") el.className = v;
    else if (k === "style") el.style.cssText = v;
    else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "checked" || k === "value" || k === "disabled" || k === "selected") el[k] = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
  }
  return el;
}

async function api(path, body) {
  const opts = body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const r = await fetch(path, opts);
  const data = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(data.error || `${r.status} ${r.statusText}`);
  return data;
}

function toast(msg, isErr = false) {
  const t = $("#toast");
  t.textContent = msg;
  t.className = "toast" + (isErr ? " err" : "");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.add("hidden"), isErr ? 7000 : 3000);
}

async function guard(fn) {
  try { return await fn(); } catch (e) { toast(e.message, true); console.error(e); }
}

function fmt(t, ms = true) {
  if (t === null || t === undefined || isNaN(t)) return "--:--";
  const neg = t < 0; t = Math.abs(t);
  const h_ = Math.floor(t / 3600), m = Math.floor(t % 3600 / 60), s = t % 60;
  const ss = ms ? s.toFixed(3).padStart(6, "0") : String(Math.floor(s)).padStart(2, "0");
  return (neg ? "-" : "") + `${h_}:${String(m).padStart(2, "0")}:${ss}`;
}

function parseTime(text) {
  const parts = String(text).trim().split(":").map(Number);
  if (parts.some(isNaN)) return null;
  return parts.reduce((acc, p) => acc * 60 + p, 0);
}

const mins = (s) => `${Math.round(s / 60)} min`;
const base = (p) => p.split(/[\\/]/).pop();
const qs = (o) => new URLSearchParams(o).toString();
const epCode = (e) => `S${String(e.season).padStart(2, "0")}E${String(e.number).padStart(2, "0")}`;
const clone = (o) => JSON.parse(JSON.stringify(o));

function modal(content) {
  const m = $("#modal"), box = $(".modal-box", m);
  box.replaceChildren(content);
  m.classList.remove("hidden");
  const close = () => m.classList.add("hidden");
  m.onclick = (e) => { if (e.target === m) close(); };
  return close;
}

// ---------------------------------------------------------------- file picker
function pickFiles({ title = "Choose files", folders = true, multi = true } = {}) {
  return new Promise((resolve) => {
    const chosen = new Set();
    const body = h("div", { class: "browser" });
    const pathLine = h("div", { class: "mono dim" });
    const close = modal(h("div", {},
      h("h3", {}, title), pathLine, body,
      h("div", { class: "row", style: "margin-top:10px" },
        h("span", { class: "dim", id: "pick-count" }, ""),
        h("span", { class: "spacer" }),
        h("button", { onclick: () => { close(); resolve(null); } }, "Cancel"),
        folders ? h("button", { id: "pick-folder", onclick: () => { close(); resolve([state.browsePath]); } },
          "Use this whole folder") : null,
        h("button", { class: "primary", onclick: () => { close(); resolve([...chosen]); } }, "Add selected"))));

    async function load(path) {
      const d = await api("/api/browse?" + qs(path ? { path } : {}));
      state.browsePath = d.path;
      pathLine.textContent = d.path || "Allowed folders (change in Settings)";
      const fb = $("#pick-folder");
      if (fb) fb.disabled = !d.path;
      body.replaceChildren(
        d.parent !== null && d.path ? h("div", { class: "entry", onclick: () => load(d.parent) }, "⬆ ..") : null,
        ...d.dirs.map((x) => h("div", { class: "entry", onclick: () => load(x.path) }, "📁 ", x.name)),
        ...d.files.map((f) => h("label", { class: "entry" },
          h("input", {
            type: "checkbox", checked: chosen.has(f.path), onchange: (e) => {
              if (!multi) chosen.clear();
              e.target.checked ? chosen.add(f.path) : chosen.delete(f.path);
              $("#pick-count").textContent = `${chosen.size} selected`;
            },
          }),
          "🎞 ", f.name, h("span", { class: "dim" }, `  ${(f.size / 1e9).toFixed(2)} GB`))));
    }
    guard(() => load(state.lastBrowse || null));
  });
}

// ---------------------------------------------------------------- scrubber
// ---- picture shape (display aspect ratio) helpers
const SHAPES = [["4:3", 4 / 3], ["16:9", 16 / 9], ["1.85:1", 1.85], ["2:1", 2], ["2.20:1", 2.2], ["2.35:1", 2.35], ["2.39:1", 2.39]];
function parseShape(text) {
  const t = String(text || "").trim().toLowerCase().replace(/\s+/g, "");
  if (!t || t === "keep") return null;
  let r;
  if (/[:/]/.test(t)) { const [a, b] = t.split(/[:/]/).map(Number); r = a / b; } else r = Number(t);
  return Number.isFinite(r) && r > 0.5 && r < 4 ? r : null;
}
function shapeName(r) {
  const hit = SHAPES.find(([, v]) => Math.abs(v - r) < 0.02);
  return hit ? hit[0] : `${r.toFixed(2)}:1`;
}
// Shape of the *whole stored frame* as it should be shown, for the preview picture.
function movieShape() {
  const mv = state.movie, v = mv.inputs[0]?.video;
  if (!v || !v.width) return null;
  const target = parseShape(mv.aspect);
  if (!target) return (v.display_width || v.width) / (v.display_height || v.height);
  const c = mv.plan?.crop;                       // [w, h, x, y] once the plan is checked
  const cw = c ? c[0] : v.width, ch = c ? c[1] : v.height;
  return (v.width / v.height) * target * (ch / cw);
}

/** Load pictures one at a time, always the newest request: stale ones are skipped so a fast drag can't queue up work. */
function latestLoader(apply) {
  let busy = false, want = null;
  const pump = () => {
    if (busy || !want) return;
    const w = want; want = null; busy = true;
    const im = new Image();
    const done = (ok) => { busy = false; if (ok) apply(w); pump(); };
    im.onload = () => done(true);
    im.onerror = () => done(false);
    im.src = w.url;
  };
  return (url, meta) => { want = { url, meta }; pump(); };
}

class Scrubber {
  /** sources: [{path, duration}] joined end to end. */
  constructor(sources, opts = {}) {
    this.sources = sources;
    this.opts = opts;
    this.offsets = [];
    let acc = 0;
    for (const s of sources) { this.offsets.push(acc); acc += s.duration; }
    this.total = acc;
    this.t = opts.start ?? Math.min(60, this.total / 10);
    this.token = 0;
    this.frameCache = new Map();
    this.playing = false;
    this.playToken = 0;
    this.muted = !!opts.muted;
    this.listen = new Set(opts.listen || [0]);       // which audio tracks (by order in the file) you hear
    this.skipCuts = opts.skipCuts !== false;       // play over cut sections unless turned off
    this.shownTok = 0;
    this.loadThumb = latestLoader((w) => { if (w.meta >= this.shownTok) this.img.src = w.url; });
    this.loadBubble = latestLoader((w) => { this.bubImg.src = w.url; });
    this.el = this.build();
    const box = this.el.querySelector(".scrub-view");
    this.img.addEventListener("load", () => this.fit());
    if (window.ResizeObserver) new ResizeObserver(() => this.fit()).observe(box);
    this.renderStrip();
    this.seek(this.t);
    if (opts.resume) this.startPlay();
  }

  locate(t) {
    for (let i = this.sources.length - 1; i >= 0; i--) {
      if (t >= this.offsets[i] - 1e-6) return { i, local: Math.max(0, t - this.offsets[i]) };
    }
    return { i: 0, local: 0 };
  }

  build() {
    this.img = h("img", { alt: "" });
    this.busy = h("div", { class: "busy" });
    // two players: while one plays, the next clip is prepared in the other, so playback continues
    this.vids = [0, 1].map(() => {
      const v = h("video", { class: "hidden", playsinline: true, preload: "auto" });
      v.addEventListener("ended", () => this.onEnded(v));
      return v;
    });
    this.tip = h("div", { class: "zoom-tip hidden" });
    this.bubImg = h("img", { alt: "" });
    this.bubTime = h("div", { class: "mono" });
    this.bubble = h("div", { class: "preview-bubble hidden" }, this.bubImg, this.bubTime);
    this.timeEl = h("span", { class: "time mono" });
    this.whereEl = h("span", { class: "dim" });
    this.strip = h("div", { class: "strip" });
    this.overlay = h("div");
    this.head = h("div", { class: "head" });
    this.timeline = h("div", { class: "timeline" }, this.strip, this.overlay, this.head);
    this.timeBox = h("input", {
      type: "text", class: "timebox mono", title: "Type a time and press Enter",
      onkeydown: (e) => { if (e.key === "Enter") { const v = parseTime(e.target.value); if (v !== null) this.seek(v); } },
    });

    // Drag along the timeline to scrub. Drag the pointer *upward* for finer control, like YouTube:
    // each step up divides how far the playhead moves per pixel (the tip above shows how much).
    const TIERS = [[0, 1], [28, 0.5], [64, 0.25], [110, 0.1], [170, 0.04], [240, 0.01]];
    let drag = null;
    const rect = () => this.timeline.getBoundingClientRect();
    const clampT = (t) => Math.min(Math.max(0, t), this.total);
    const absT = (e) => clampT((e.clientX - rect().left) / rect().width * this.total);
    this.timeline.addEventListener("pointerdown", (e) => {
      this.root.focus({ preventScroll: true });
      this.timeline.setPointerCapture(e.pointerId);
      drag = { x: e.clientX, t: absT(e), f: 1, wasPlaying: this.playing };
      if (this.playing) this.halt();
      this.seek(drag.t, true);
    });
    const showBubble = (e, t) => {
      const wr = this.tlWrap.getBoundingClientRect();
      const { i, local } = this.locate(t);
      this.bubTime.textContent = fmt(t, false);
      this.bubble.style.left = `${Math.min(Math.max(90, e.clientX - wr.left), wr.width - 90)}px`;
      this.bubble.classList.remove("hidden");
      this.loadBubble(`/api/thumb?${qs({ path: this.sources[i].path, t: (Math.round(local / 2) * 2).toFixed(1), w: 240 })}`);
    };
    this.timeline.addEventListener("pointerleave", () => { if (!drag) this.bubble.classList.add("hidden"); });
    this.timeline.addEventListener("pointermove", (e) => {
      if (!drag) { showBubble(e, absT(e)); return; }
      const r = rect();
      const dy = Math.max(0, r.top - e.clientY);
      const f = TIERS.reduce((acc, [d, k]) => (dy >= d ? k : acc), 1);
      if (f !== drag.f) { drag.f = f; drag.x = e.clientX; drag.t = this.t; }   // keep the playhead where it is
      this.seek(f === 1 ? absT(e) : clampT(drag.t + (e.clientX - drag.x) / r.width * this.total * f), true);
      if (f === 1) { this.tip.classList.add("hidden"); showBubble(e, absT(e)); }
      else {
        this.bubble.classList.add("hidden");
        const wr = this.tlWrap.getBoundingClientRect();
        this.tip.textContent = `Fine scrubbing ×${f}  ·  ${(this.total * f / r.width).toFixed(2)} s per pixel`;
        this.tip.style.left = `${Math.min(Math.max(80, e.clientX - wr.left), wr.width - 80)}px`;
        this.tip.classList.remove("hidden");
      }
    });
    const endDrag = () => {
      if (!drag) return;
      const resume = drag.wasPlaying;
      drag = null;
      this.tip.classList.add("hidden");
      this.bubble.classList.add("hidden");
      this.seek(this.t);
      if (resume) this.startPlay();
    };
    this.timeline.addEventListener("pointerup", endDrag);
    this.timeline.addEventListener("pointercancel", endDrag);
    this.tlWrap = h("div", { class: "tl-wrap" }, this.timeline, this.tip, this.bubble);

    const btn = (label, fn, title) => h("button", { class: "small", title, onclick: fn }, label);
    const extra = this.opts.markButtons ? [
      h("span", { class: "spacer" }),
      h("button", { class: "small", title: "First frame to remove  [I]", onclick: () => this.mark("in") }, "✂ Cut from here"),
      h("button", { class: "small", title: "First frame to keep again  [O]", onclick: () => this.mark("out") }, "Resume here ▶"),
    ] : [];
    this.root = h("div", { class: "scrubber", tabindex: "0" },
      h("div", { class: "scrub-view" }, this.img, ...this.vids, this.busy),
      h("div", { class: "scrub-info" }, this.timeEl, this.whereEl),
      this.tlWrap,
      h("div", { class: "controls" },
        btn("−10s", () => this.go(this.t - 10), "Up arrow"),
        btn("−1s", () => this.go(this.t - 1), "Shift+Left"),
        btn("◀ frame", () => this.step(-1), "Left arrow"),
        btn("frame ▶", () => this.step(1), "Right arrow"),
        btn("+1s", () => this.go(this.t + 1), "Shift+Right"),
        btn("+10s", () => this.go(this.t + 10), "Down arrow"),
        this.timeBox,
        this.playBtn = btn("▶ Play", () => this.toggle(), "Space"),
        this.muteBtn = btn(this.muted ? "🔇" : "🔊", () => this.setMuted(!this.muted), "Mute  [M]"),
        this.opts.cuts ? h("label", { class: "inline", title: "While playing, jump over the cut sections. Turn off to hear and see them." },
          h("input", { type: "checkbox", checked: this.skipCuts, onchange: (e) => { this.skipCuts = e.target.checked; } }), "Skip cuts") : null,
        ...extra),
      h("div", { class: "kbd" }, "Keys: Space play/pause · ←/→ frame · Shift+←/→ 1s · ↑/↓ 10s · drag the timeline upward for fine scrubbing",
        this.opts.markButtons ? " · I cut from here · O resume here" : ""));
    this.root.addEventListener("keydown", (e) => this.onKey(e));
    this.root.addEventListener("click", (e) => {
      if (!["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName)) this.root.focus({ preventScroll: true });
    });
    new ResizeObserver(() => this.renderStrip()).observe(this.timeline);
    return this.root;
  }

  onKey(e) {
    if (["INPUT", "SELECT", "TEXTAREA"].includes(e.target.tagName) || e.ctrlKey || e.metaKey || e.altKey) return;
    const k = e.key;
    if (k === "ArrowLeft") { e.shiftKey ? this.go(this.t - 1) : this.step(-1); }
    else if (k === "ArrowRight") { e.shiftKey ? this.go(this.t + 1) : this.step(1); }
    else if (k === "ArrowUp") this.go(this.t - 10);
    else if (k === "ArrowDown") this.go(this.t + 10);
    else if (k === " ") this.toggle();
    else if (k === "m" || k === "M") this.setMuted(!this.muted);
    else if ((k === "i" || k === "I") && this.opts.markButtons) this.mark("in");
    else if ((k === "o" || k === "O") && this.opts.markButtons) this.mark("out");
    else return;
    e.preventDefault();
  }

  renderStrip() {
    const w = this.timeline.clientWidth || 800;
    const n = Math.max(6, Math.floor(w / 100));
    if (this._stripN === n) return;
    this._stripN = n;
    this.strip.replaceChildren(...Array.from({ length: n }, (_, k) => {
      const { i, local } = this.locate((k + 0.5) / n * this.total);
      return h("div", { style: `background-image:url('/api/thumb?${qs({ path: this.sources[i].path, t: local.toFixed(1) })}')` });
    }));
    this.renderOverlay();
  }

  /** Cheap update used every frame while playing. */
  tickHead() {
    this.head.style.left = `${(this.t / this.total * 100).toFixed(4)}%`;
    const now = performance.now();
    if (now - (this._lastInfo || 0) > 200) {
      this._lastInfo = now;
      this.updateInfo();
      if (this.pendingIn !== undefined) this.renderOverlay();
    }
  }

  renderOverlay() {
    const pct = (t) => `${(t / this.total * 100).toFixed(4)}%`;
    const parts = [];
    for (let i = 1; i < this.sources.length; i++) {
      parts.push(h("div", { class: "disc", style: `left:${pct(this.offsets[i])}`, title: `Disc ${i + 1} starts` }));
    }
    for (const c of this.opts.chapters?.() || []) {
      parts.push(h("div", { class: "chap", style: `left:${pct(c.time)}`, title: `${c.title} ${fmt(c.time)}` }));
    }
    for (const c of this.opts.cuts?.() || []) {
      parts.push(h("div", { class: "cut", style: `left:${pct(c.start)};width:${pct(c.end - c.start)}`, title: `Cut ${fmt(c.start)} - ${fmt(c.end)}` }));
    }
    if (this.pendingIn !== undefined) {
      parts.push(h("div", { class: "pending", style: `left:${pct(this.pendingIn)};width:${pct(Math.max(0, this.t - this.pendingIn))}` }));
    }
    this.overlay.replaceChildren(...parts);
    this.head.style.left = pct(this.t);
  }

  async seek(t, fast = false) {
    this.t = Math.min(Math.max(0, t), Math.max(0, this.total - 0.001));
    this.exact = null;
    this.updateInfo();
    this.renderOverlay();
    const { i, local } = this.locate(this.t);
    const my = ++this.token;
    if (fast) {
      this.loadThumb(`/api/thumb?${qs({ path: this.sources[i].path, t: local.toFixed(1), w: 640 })}`, my);
      clearTimeout(this._deb);
      this._deb = setTimeout(() => { if (my === this.token) this.loadExact(my); }, 350);
    } else {
      this.loadExact(my);
    }
  }

  fit() {
    const r = this.opts.shape?.();
    const box = this.el.querySelector(".scrub-view");
    const W = box.clientWidth, H = box.clientHeight;
    const st = this.img.style;
    if (!r || !W || !H) {
      st.width = st.height = st.maxWidth = st.maxHeight = st.objectFit = "";
      for (const v of this.vids) v.style.cssText = "";
      return;
    }
    let w = W, hh = W / r;
    if (hh > H) { hh = H; w = H * r; }
    Object.assign(st, { width: `${w}px`, height: `${hh}px`, maxWidth: "none", maxHeight: "none", objectFit: "fill" });
    for (const v of this.vids) {
      Object.assign(v.style, { inset: "auto", left: "50%", top: "50%", transform: "translate(-50%, -50%)",
        width: `${w}px`, height: `${hh}px`, objectFit: "fill" });
    }
  }

  loadExact(my) {
    const { i, local } = this.locate(this.t);
    this.busy.textContent = "decoding…";
    const url = `/api/frame?${qs({ path: this.sources[i].path, t: local.toFixed(4), w: 960 })}`;
    const im = new Image();
    im.onload = () => { if (my === this.token) { this.shownTok = my; this.img.src = url; this.busy.textContent = ""; } };
    im.onerror = () => { if (my === this.token) this.busy.textContent = "could not decode frame"; };
    im.src = url;
  }

  async frameTimes(i, local) {
    const key = `${i}:${Math.floor(local / 2)}`;
    if (!this.frameCache.has(key)) {
      this.frameCache.set(key, api(`/api/frames?${qs({ path: this.sources[i].path, t: local.toFixed(3) })}`)
        .then((d) => d.times));
    }
    return this.frameCache.get(key);
  }

  /** Real timestamp of the frame currently shown (first frame >= t). */
  async exactTime() {
    const { i, local } = this.locate(this.t);
    const times = await this.frameTimes(i, local);
    const f = times.find((x) => x >= local - 0.0005);
    return f === undefined ? this.t : this.offsets[i] + f;
  }

  async step(dir) {
    if (this.playing) { this.halt(); await this.seek(this.t); }
    const { i, local } = this.locate(this.t);
    let times = await this.frameTimes(i, local);
    let cur = times.findIndex((x) => x >= local - 0.0005);
    if (cur < 0) cur = times.length;
    let target = times[cur + (dir > 0 ? 1 : -1)];
    if (target === undefined) {
      times = await api(`/api/frames?${qs({ path: this.sources[i].path, t: (local + dir * 1.5).toFixed(3) })}`).then((d) => d.times);
      target = dir > 0 ? times.find((x) => x > local + 0.0005) : [...times].reverse().find((x) => x < local - 0.0005);
    }
    if (target === undefined) return;
    await this.seek(this.offsets[i] + target);
    this.exact = this.t;
    this.updateInfo();
  }

  updateInfo() {
    const { i, local } = this.locate(this.t);
    this.timeEl.textContent = fmt(this.t);
    this.timeBox.value = fmt(this.t);
    this.whereEl.textContent = (this.sources.length > 1 ? `disc ${i + 1} @ ${fmt(local)} · ` : "")
      + `${base(this.sources[i].path)} · total ${fmt(this.total, false)}`;
    this.opts.onMove?.(this.t);
  }

  // ---------------------------------------------------------------- playback
  // Plays short browser-friendly clips back to back, preparing the next one while the current one
  // plays. The timeline playhead follows the video, so it is the progress bar.
  toggle() { this.playing ? this.stopPlay() : this.startPlay(); }

  /** Hear this audio track as well / stop hearing it. Several can play together. */
  toggleListen(ord) {
    if (this.listen.has(ord)) this.listen.delete(ord); else this.listen.add(ord);
    this.opts.onListen?.([...this.listen]);
    this.next = null;
    if (this.playing) this.go(this.t);          // restart right here with the new mix (clips are cached after the first time)
    else this.busy.textContent = this.listen.size ? "" : "no audio selected";
  }

  setMuted(m) {
    this.muted = m;
    for (const v of this.vids) v.muted = m;
    this.muteBtn.textContent = m ? "🔇" : "🔊";
  }

  segAt(g, dur) {
    const { i, local } = this.locate(g);
    const l = Math.round(local * 100) / 100;
    const d = Math.min(dur, this.sources[i].duration - l);
    return d < 0.1 ? null : { i, local: l, dur: Math.round(d * 100) / 100, g0: this.offsets[i] + l };
  }

  prepare(seg, v, tok) {
    return new Promise((resolve) => {
      const done = (ok) => { v.oncanplay = v.onerror = null; resolve(ok && tok === this.playToken ? { ...seg, v } : null); };
      v.oncanplay = () => done(true);
      v.onerror = () => done(false);
      v.muted = this.muted;
      v.src = `/api/clip?${qs({ path: this.sources[seg.i].path, t: seg.local.toFixed(2), dur: seg.dur.toFixed(2),
        audio: [...this.listen].sort((a, b) => a - b).join(",") || "none" })}`;
      v.load();
    });
  }

  async startPlay() {
    if (this.playing) return;
    if (this.t >= this.total - 0.3) this.t = 0;
    const jump = this.skipCuts ? this.cutEnd(this.t) : null;
    if (jump !== null) {
      if (jump >= this.total - 0.3) { toast("Everything from here to the end is cut."); return; }
      this.t = jump;
    }
    const seg = this.segAt(this.t, 6);        // a short first clip so playback starts quickly
    if (!seg) return;
    this.playing = true;
    const tok = ++this.playToken;
    this.playBtn.textContent = "⏸ Pause";
    this.busy.textContent = "preparing preview…";
    const first = await this.prepare(seg, this.vids[0], tok);
    if (!first) {
      if (tok === this.playToken) { this.halt(); this.busy.textContent = "could not play this part"; }
      return;
    }
    this.busy.textContent = "";
    this.cur = first;
    this.vids[1].classList.add("hidden");
    first.v.classList.remove("hidden");
    this.fit();
    try { await first.v.play(); } catch (e) { /* autoplay blocked: Space again */ }
    this.prefetchNext(tok);
    this.tick(tok);
  }

  prefetchNext(tok) {
    const c = this.cur;
    let i = c.i, local = c.local + c.dur;
    if (local >= this.sources[i].duration - 0.1) { i += 1; local = 0; }
    const seg = i < this.sources.length ? this.segAt(this.offsets[i] + local, 20) : null;
    const other = this.vids[this.vids[0] === c.v ? 1 : 0];
    this.next = seg ? this.prepare(seg, other, tok) : null;
  }

  async onEnded(v) {
    if (!this.playing || !this.cur || this.cur.v !== v) return;
    const tok = this.playToken;
    const n = this.next ? await this.next : null;
    if (tok !== this.playToken) return;
    if (!n) { this.stopPlay(); return; }
    const old = this.cur.v;
    this.cur = n;
    n.v.classList.remove("hidden");
    this.fit();
    try { await n.v.play(); } catch (e) { /* ignore */ }
    old.classList.add("hidden");
    this.prefetchNext(tok);
  }

  /** If t is inside a cut (or a chain of touching cuts), where the movie resumes. */
  cutEnd(t) {
    let end = null, at = t;
    for (;;) {
      const c = (this.opts.cuts?.() || []).find((c) => at >= c.start - 0.02 && at < c.end - 0.001);
      if (!c) return end;
      end = at = c.end;
    }
  }

  skipTo(end) {
    const c = this.cur;
    if (end >= this.total - 0.05) { this.t = this.total; return this.stopPlay(); }
    if (c && end >= c.g0 && end < c.g0 + c.dur - 0.3) {     // inside the clip we already have: just hop
      c.v.currentTime = end - c.g0;
      this.t = end;
      this.tickHead();
    } else this.go(end);
  }

  tick(tok) {
    if (!this.playing || tok !== this.playToken) return;
    if (this.cur) {
      this.t = Math.min(this.cur.g0 + this.cur.v.currentTime, Math.max(0, this.total - 0.001));
      const end = this.skipCuts ? this.cutEnd(this.t) : null;
      if (end !== null) { this.skipTo(end); if (!this.playing || tok !== this.playToken) return; }
      this.tickHead();
    }
    requestAnimationFrame(() => this.tick(tok));
  }

  /** Stop playing without touching the picture. */
  halt() {
    this.playing = false;
    this.playToken++;
    this.next = null;
    this.cur = null;
    for (const v of this.vids) {
      v.pause();
      v.oncanplay = v.onerror = null;
      v.removeAttribute("src");
      v.load();
      v.classList.add("hidden");
    }
    this.busy.textContent = "";
    this.playBtn.textContent = "▶ Play";
  }

  /** Pause and show the exact frame we stopped on, ready for frame stepping. */
  stopPlay() {
    this.halt();
    return this.seek(this.t);
  }

  /** Jump; keeps playing if we were playing. */
  go(t) {
    const was = this.playing;
    if (was) this.halt();
    this.t = Math.min(Math.max(0, t), Math.max(0, this.total - 0.001));
    if (was) { this.updateInfo(); this.renderOverlay(); this.startPlay(); } else this.seek(this.t);
  }

  async mark(kind) {
    if (this.playing) await this.stopPlay();
    const t = await this.exactTime();
    if (kind === "in") { this.pendingIn = t; toast(`Cut starts at ${fmt(t)} - now move to where the movie should resume and press "Resume here"`); }
    else {
      if (this.pendingIn === undefined) { toast("Press \"Cut from here\" first", true); return; }
      if (t <= this.pendingIn) { toast("Resume point must be after the cut start", true); return; }
      this.opts.onCut?.({ start: this.pendingIn, end: t });
      this.pendingIn = undefined;
    }
    this.renderOverlay();
  }
}

// ---------------------------------------------------------------- track editor
function trackEditor(plan, { onChange, defaults, listen } = {}) {
  const wrap = h("div");
  const audioOrd = new Map(plan.tracks.filter((t) => t.type === "audio").sort((a, b) => a.id - b.id).map((t, n) => [t.id, n]));
  const changed = () => { render(); onChange?.(plan); };
  function render() {
    const rows = plan.tracks.map((t) => {
      const set = (k) => (e) => {
        t[k] = e.target.type === "checkbox" ? e.target.checked : e.target.value;
        if (k === "default" && t.default) {
          for (const o of plan.tracks) if (o !== t && o.type === t.type) o.default = false;
        }
        changed();
      };
      return h("tr", { class: t.keep ? "" : "off" },
        h("td", { class: "narrow" }, h("input", { type: "checkbox", checked: t.keep, onchange: set("keep") })),
        listen ? h("td", { class: "narrow" }, t.type === "audio" ? h("button", {
          class: "small" + (listen.has(audioOrd.get(t.id)) ? " on" : ""),
          title: "Hear this track in the preview (click more than one to hear them together)",
          onclick: () => { listen.toggle(audioOrd.get(t.id)); render(); } }, listen.has(audioOrd.get(t.id)) ? "🔊 on" : "🔈 hear") : "") : null,
        h("td", { class: "narrow" }, { video: "🎞 Video", audio: "🔊 Audio", subtitles: "💬 Subs" }[t.type] || t.type),
        h("td", { class: "narrow" }, t.codec),
        h("td", { style: "width:70px" }, h("input", { type: "text", value: t.language || "", onchange: set("language") })),
        h("td", {}, h("input", { type: "text", value: t.name || "", placeholder: "(no name)", onchange: set("name") })),
        h("td", { class: "narrow" }, h("label", { class: "inline" }, h("input", { type: "checkbox", checked: t.default, onchange: set("default") }), "default")),
        h("td", { class: "narrow" }, h("label", { class: "inline" }, h("input", { type: "checkbox", checked: t.forced, onchange: set("forced") }), "forced")),
        h("td", { class: "narrow dim" }, t.props || (t.sub_kind ? t.sub_kind.toUpperCase() : "")),
        h("td", { class: "narrow dim" }, `#${t.id}`));
    });
    wrap.replaceChildren(
      h("table", { class: "grid" },
        h("tr", {}, ...["Keep", ...(listen ? ["Listen"] : []), "Type", "Codec", "Lang", "Name", "Default", "Forced", "Properties", "ID"].map((x) => h("th", {}, x))),
        ...rows),
      h("div", { class: "row", style: "margin-top:8px" },
        h("label", { class: "inline" }, h("input", { type: "checkbox", checked: plan.chapters !== false, onchange: (e) => { plan.chapters = e.target.checked; changed(); } }), "Keep chapters"),
        h("label", { class: "inline" }, h("input", { type: "checkbox", checked: !!plan.tags, onchange: (e) => { plan.tags = e.target.checked; changed(); } }), "Keep tags"),
        h("span", { class: "spacer" }),
        defaults ? h("button", { class: "small", onclick: () => { Object.assign(plan, clone(defaults)); changed(); } }, "Reset to defaults") : null));
  }
  render();
  return wrap;
}

function audioOutputsEditor(outputs, onChange) {
  const wrap = h("div");
  function render() {
    wrap.replaceChildren(h("table", { class: "grid" },
      h("tr", {}, ...["Keep", "From track", "Encoder", "Bitrate", "Channels", "Name", "Default"].map((x) => h("th", {}, x))),
      ...outputs.map((o) => {
        const set = (k, num) => (e) => {
          o[k] = e.target.type === "checkbox" ? e.target.checked : (num ? Number(e.target.value) : e.target.value);
          if (k === "default" && o.default) outputs.forEach((x) => { if (x !== o) x.default = false; });
          render(); onChange?.();
        };
        return h("tr", { class: o.keep === false ? "off" : "" },
          h("td", { class: "narrow" }, h("input", { type: "checkbox", checked: o.keep !== false, onchange: set("keep") })),
          h("td", { class: "narrow" }, `#${o.source}`),
          h("td", { class: "narrow" }, h("select", { onchange: set("encoder") },
            ...["ac3", "eac3", "aac", "libopus", "flac"].map((x) => h("option", { value: x, selected: o.encoder === x }, x)))),
          h("td", { style: "width:90px" }, h("input", { type: "number", value: o.bitrate, style: "width:80px", onchange: set("bitrate", true) })),
          h("td", { style: "width:80px" }, h("input", { type: "number", value: o.channels, style: "width:60px", onchange: set("channels", true) })),
          h("td", {}, h("input", { type: "text", value: o.name, onchange: set("name") })),
          h("td", { class: "narrow" }, h("input", { type: "checkbox", checked: !!o.default, onchange: set("default") })));
      })));
  }
  render();
  return wrap;
}

// ---------------------------------------------------------------- state
const state = {
  settings: null,
  tv: newTv(),
  movie: newMovie(),
  browsePath: null,
};

function newTv() {
  return { id: null, name: "", files: [], show: null, episodes: [], used: {}, assignments: {},
           plans: {}, defaults: {}, sel: null, preview: null, startId: null };
}
function newMovie() {
  return { id: null, name: "", inputs: [], title: "", year: "", cuts: [], mode: "render",
           preset: "", crop: "preset", speed: "", aspect: "", aspect_square: false, track_plan: null, audio_outputs: null, plan: null };
}

// ---------------------------------------------------------------- projects (save / load)
let saveTimer = null;
function autosave(kind) {
  clearTimeout(saveTimer);
  saveTimer = setTimeout(() => guard(() => saveProject(kind, true)), 1200);
}

function projectData(kind) {
  const s = state[kind];
  if (kind === "tv") {
    const { files, show, assignments, plans, defaults, startId } = s;
    return { files, show, assignments, plans, defaults, startId };
  }
  const { inputs, title, year, cuts, mode, preset, crop, speed, aspect, aspect_square, track_plan, audio_outputs } = s;
  return { inputs, title, year, cuts, mode, preset, crop, speed, aspect, aspect_square, track_plan, audio_outputs };
}

async function saveProject(kind, quiet = false) {
  const s = state[kind];
  const name = kind === "tv" ? (s.show ? `${s.show.name}` : s.name || "TV batch")
    : (s.title ? `${s.title}${s.year ? ` (${s.year})` : ""}` : "Movie");
  if (kind === "tv" && !s.files.length && !s.show) return;
  if (kind === "movie" && !s.inputs.length) return;
  const r = await api("/api/project", { id: s.id, kind, name, data: projectData(kind) });
  s.id = r.id; s.name = name;
  if (!quiet) toast("Saved");
  renderProjectBar();
}

async function openProject(kind) {
  const list = await api(`/api/projects?kind=${kind}`);
  const close = modal(h("div", {},
    h("h3", {}, kind === "tv" ? "Saved TV batches" : "Saved movies"),
    list.length ? null : h("p", { class: "dim" }, "Nothing saved yet."),
    ...list.map((p) => h("div", { class: "row", style: "padding:4px 0" },
      h("button", {
        onclick: async () => {
          const full = await api(`/api/project?id=${p.id}`);
          state[kind] = Object.assign(kind === "tv" ? newTv() : newMovie(), full.data, { id: p.id, name: p.name });
          close();
          if (kind === "tv" && state.tv.show) await loadEpisodes(state.tv.show.id, true);
          kind === "tv" ? renderTv() : renderMovie();
        },
      }, "Open"),
      h("span", { class: "grow" }, p.name),
      h("span", { class: "dim" }, new Date(p.updated * 1000).toLocaleString()),
      h("button", { class: "small danger", onclick: async () => { await api("/api/project/delete", { id: p.id }); close(); openProject(kind); } }, "Delete")))));
}

function renderProjectBar() {
  const tab = currentTab();
  const bar = $("#project-bar");
  if (tab !== "tv" && tab !== "movie") { bar.replaceChildren(); return; }
  const s = state[tab];
  bar.replaceChildren(
    h("span", { class: "dim" }, s.id ? `Project: ${s.name}` : "Unsaved"),
    h("button", { class: "small", onclick: () => { state[tab] = tab === "tv" ? newTv() : newMovie(); tab === "tv" ? renderTv() : renderMovie(); renderProjectBar(); } }, "New"),
    h("button", { class: "small", onclick: () => guard(() => openProject(tab)) }, "Open…"),
    h("button", { class: "small", onclick: () => guard(() => saveProject(tab)) }, "Save"));
}

// ================================================================= TV
async function loadEpisodes(showId, keep = false) {
  const d = await api(`/api/tv/episodes?show=${showId}`);
  state.tv.show = { id: d.show.id, name: d.show.name, year: d.show.year };
  state.tv.episodes = d.episodes;
  state.tv.used = d.used;
  if (!keep) state.tv.startId = null;
}

const epById = (id) => state.tv.episodes.find((e) => e.id === id);

function assign(path, epId, add = false) {
  const tv = state.tv;
  // An episode lives in one file only: take it away from any other file.
  for (const [p, a] of Object.entries(tv.assignments)) {
    if (p !== path) a.episodes = (a.episodes || []).filter((x) => x !== epId);
  }
  const a = tv.assignments[path] || (tv.assignments[path] = { episodes: [] });
  if (add) {
    if (!a.episodes.includes(epId)) a.episodes.push(epId);
  } else {
    a.episodes = [epId];
  }
  a.episodes.sort((x, y) => { const ex = epById(x), ey = epById(y); return ex.season - ey.season || ex.number - ey.number; });
  a.kind = a.episodes.length > 1 ? "double" : "episode";
  a.why = "set by you";
  tv.preview = null;
  autosave("tv");
}

function unassign(path, epId = null) {
  const a = state.tv.assignments[path];
  if (!a) return;
  a.episodes = epId === null ? [] : a.episodes.filter((x) => x !== epId);
  a.kind = a.episodes.length ? a.kind : "extra";
  a.why = "set by you";
  state.tv.preview = null;
  autosave("tv");
}

function shiftAssignments(fromPath, dir) {
  // Move every assignment from this file onward one episode later/earlier.
  const tv = state.tv;
  const regular = tv.episodes.filter((e) => !e.special);
  const idx = tv.files.findIndex((f) => f.path === fromPath);
  for (const f of tv.files.slice(idx)) {
    const a = tv.assignments[f.path];
    if (!a || !a.episodes.length) continue;
    a.episodes = a.episodes.map((id) => {
      const k = regular.findIndex((e) => e.id === id) + dir;
      return regular[Math.min(Math.max(k, 0), regular.length - 1)].id;
    });
    a.why = "shifted";
  }
  tv.preview = null;
  autosave("tv");
}

function renderTv() {
  const tv = state.tv;
  const root = $("#tab-tv");
  const scrubHost = h("div");
  const selFile = tv.files.find((f) => f.path === tv.sel);

  // ---- step 1: files
  const filesPanel = h("div", { class: "panel" },
    h("h2", {}, h("span", { class: "step" }, "1"), "Ripped titles",
      h("span", { class: "spacer" }),
      h("button", { class: "small", onclick: () => guard(addTvFiles) }, "Add folder / files…"),
      tv.files.length ? h("button", { class: "small", onclick: () => { tv.files = []; tv.assignments = {}; tv.plans = {}; tv.sel = null; renderTv(); } }, "Clear") : null),
    tv.files.length ? null : h("p", { class: "dim" }, "Add the folder ARM made for a disc (e.g. title_t00.mkv, title_t01.mkv …)."),
    h("div", { class: "filelist" }, ...tv.files.map((f) => fileCard(f))));

  // ---- step 2: show
  const showPanel = h("div", { class: "panel" },
    h("h2", {}, h("span", { class: "step" }, "2"), "Show",
      tv.show ? h("span", {}, `${tv.show.name} (${tv.show.year || "?"})`) : null),
    h("div", { class: "row" },
      h("input", { type: "text", id: "show-q", class: "grow", placeholder: "Search TVmaze for the show…", value: tv.show?.name || tv.query || "",
        onkeydown: (e) => { if (e.key === "Enter") guard(searchShow); } }),
      h("button", { onclick: () => guard(searchShow) }, "Search"),
      h("button", { onclick: () => guard(typedShow) }, "Not listed? Type it myself…")),
    h("div", { class: "results", id: "show-results" }));

  // ---- viewer + compare
  const viewer = h("div", { class: "panel" },
    h("h2", {}, "Viewer", selFile ? h("span", { class: "dim" }, base(selFile.path)) : null),
    selFile ? scrubHost : h("p", { class: "dim" }, "Click a title to scrub through it."),
    selFile ? compareCard(selFile) : null);

  // ---- step 3: episodes
  const epPanel = h("div", { class: "panel" },
    h("h2", {}, h("span", { class: "step" }, "3"), "Match episodes"),
    tv.show ? h("div", { class: "row" },
      h("span", { class: "dim" }, "Start at"),
      h("select", { id: "start-ep", onchange: (e) => { tv.startId = Number(e.target.value) || null; } },
        h("option", { value: "" }, "first episode not done yet"),
        ...tv.episodes.filter((e) => !e.special).map((e) => h("option", { value: e.id, selected: tv.startId === e.id }, `${epCode(e)} ${e.name}`))),
      h("button", { class: "primary", disabled: !tv.files.length, onclick: () => guard(suggest) }, "Suggest pairing"),
      h("button", { onclick: () => { tv.assignments = {}; tv.preview = null; renderTv(); } }, "Clear pairing"))
      : h("p", { class: "dim" }, "Pick the show first."),
    tv.show ? h("p", { class: "dim", style: "font-size:12px" },
      "Select a title on the left, then click an episode to pair it. Shift+click adds a second episode (double-length titles). Episodes already done on earlier discs are faded.") : null,
    tv.show ? episodeList() : null);

  // ---- step 4: tracks
  const tracksPanel = h("div", { class: "panel" },
    h("h2", {}, h("span", { class: "step" }, "4"), "Tracks", selFile ? h("span", { class: "dim" }, base(selFile.path)) : null),
    selFile ? tvTrackEditor(selFile) : h("p", { class: "dim" }, "Select a title to check its tracks. The defaults follow your rules (5.1 AC-3 default + AAC \"Stereo\", PGS > SRT > VobSub, no tags)."));

  // ---- step 5: names + apply
  const applyPanel = h("div", { class: "panel" },
    h("h2", {}, h("span", { class: "step" }, "5"), "Name & write episodes"),
    h("div", { class: "row" },
      h("button", { disabled: !tv.show || !tv.files.length, onclick: () => guard(previewTv) }, "Preview names"),
      h("button", { class: "primary", disabled: !tv.preview || tv.preview.problems.length, onclick: () => guard(applyTv) }, "Write episodes"),
      h("span", { class: "dim" }, state.settings?.tv_library ? `→ ${state.settings.tv_library}` : "Set the TV library folder in Settings")),
    tv.preview ? previewTable(tv.preview) : null,
    tv.show ? historyBox() : null);

  root.replaceChildren(
    h("div", { class: "cols" },
      h("div", {}, filesPanel, viewer),
      h("div", {}, showPanel, epPanel)),
    tracksPanel, applyPanel);

  if (selFile) {
    tv.scrubber = new Scrubber([{ path: selFile.path, duration: selFile.duration }], {
      chapters: () => selFile.chapters || [],
      start: Math.min(selFile.duration * 0.25, 120),
      listen: tv.listen, onListen: (l) => { tv.listen = l; },
    });
    scrubHost.append(tv.scrubber.el, openingStrip(selFile, tv.scrubber));
  }
}

/** The first minute or two, as pictures: episode title cards and opening narration usually show who this is. */
function openingStrip(f, scrubber) {
  const times = [3, 10, 20, 35, 55, 90, 150].filter((t) => t < f.duration - 1);
  return h("div", {},
    h("div", { class: "dim", style: "margin-top:10px" }, "Opening of this title (click a picture to jump there)"),
    h("div", { class: "opening" }, ...times.map((t) => h("figure", { onclick: () => scrubber.seek(t) },
      h("img", { src: `/api/thumb?${qs({ path: f.path, t, w: 320 })}`, loading: "lazy" }),
      h("figcaption", {}, fmt(t, false))))));
}

function fileCard(f) {
  const tv = state.tv;
  const a = tv.assignments[f.path];
  const chips = [];
  if (a && a.episodes.length) {
    for (const id of a.episodes) {
      const e = epById(id);
      chips.push(h("span", { class: "chip" }, e ? `${epCode(e)} ${e.name}` : `#${id}`,
        h("button", { title: "Remove", onclick: (ev) => { ev.stopPropagation(); unassign(f.path, id); renderTv(); } }, "✕")));
    }
  } else if (a && (a.kind === "extra" || a.kind === "playall")) {
    chips.push(h("span", { class: "chip extra" }, a.kind === "playall" ? "Play All - skipped" : "Extra - skipped"));
  } else {
    chips.push(h("span", { class: "chip none" }, "not paired"));
  }
  const plan = tv.plans[f.path];
  const edited = plan && JSON.stringify(plan) !== JSON.stringify(f.plan);
  return h("div", { class: "file" + (tv.sel === f.path ? " sel" : ""), onclick: () => { tv.sel = f.path; renderTv(); } },
    h("img", { src: `/api/thumb?${qs({ path: f.path, t: Math.min(25, f.duration * 0.05).toFixed(1) })}`, loading: "lazy" }),
    h("div", { class: "grow" },
      h("div", { class: "name" }, base(f.path)),
      h("div", { class: "dim" }, `${fmt(f.duration, false)} · ${(f.size / 1e9).toFixed(2)} GB`,
        edited ? h("span", { title: "custom track choices" }, " · tracks edited") : null),
      h("div", { class: "chips" }, ...chips),
      a?.why ? h("div", { class: "why" }, a.why) : null),
    h("button", { class: "small", title: "Take this title out of the list (the file is not deleted)",
      onclick: (ev) => { ev.stopPropagation(); removeTvFile(f.path); } }, "✕"));
}

function compareCard(f) {
  const a = state.tv.assignments[f.path];
  if (!a || !a.episodes.length) return h("p", { class: "dim", style: "margin-top:8px" }, "Not paired yet.");
  const shift = h("div", { class: "row", style: "margin-top:4px" },
    h("span", { class: "dim" }, "Off by one from this title on?"),
    h("button", { class: "small", title: "Move this title and every later one to the previous episode", onclick: () => { shiftAssignments(f.path, -1); renderTv(); } }, "◀ All one episode earlier"),
    h("button", { class: "small", title: "Move this title and every later one to the next episode", onclick: () => { shiftAssignments(f.path, 1); renderTv(); } }, "All one episode later ▶"));
  return h("div", { class: "compare", style: "margin-top:10px" }, shift,
    ...a.episodes.map((id) => {
      const e = epById(id);
      if (!e) return null;
      return h("div", { class: "row", style: "align-items:flex-start;flex-wrap:nowrap" },
        e.image ? h("img", { src: e.image, style: "width:200px" }) : null,
        h("div", {},
          h("div", {}, h("b", {}, `${epCode(e)} · ${e.name}`)),
          h("div", { class: "dim" }, `${e.airdate || ""}${e.runtime ? ` · ${e.runtime} min slot` : ""} · this title ${mins(f.duration)}`),
          h("p", { style: "font-size:12.5px" }, e.summary || "")));
    }));
}

function episodeList() {
  const tv = state.tv;
  const mine = {};
  for (const [p, a] of Object.entries(tv.assignments)) for (const id of a.episodes || []) mine[id] = p;
  const groups = {};
  for (const e of tv.episodes) (groups[e.season] ||= []).push(e);
  return h("div", { class: "eplist" },
    ...Object.keys(groups).sort((a, b) => (a === "0") - (b === "0") || a - b).map((season) => [
      h("h3", {}, season === "0" ? "Specials (Season 00 - numbering may differ from Jellyfin)" : `Season ${season}`),
      ...groups[season].map((e) => {
        const used = tv.used[e.id];
        const cls = "ep" + (mine[e.id] ? " mine" : "") + (used && !mine[e.id] ? " used" : "");
        return h("div", {
          class: cls, title: used ? `Already done: ${used}` : "",
          onclick: (ev) => {
            if (!tv.sel) { toast("Select a title on the left first", true); return; }
            assign(tv.sel, e.id, ev.shiftKey); renderTv();
          },
        },
          e.image ? h("img", { src: e.image, loading: "lazy" }) : h("div", { style: "width:96px;aspect-ratio:16/9;background:#000;border-radius:4px" }),
          h("div", {},
            h("div", {}, h("span", { class: "code" }, epCode(e)), e.name),
            h("div", { class: "meta" }, [e.airdate, e.runtime ? `${e.runtime} min` : "",
              mine[e.id] ? `→ ${base(mine[e.id])}` : "", used && !mine[e.id] ? "done" : ""].filter(Boolean).join(" · ")),
            h("div", { class: "sum" }, e.summary || "")));
      })]));
}

const listenApi = (get) => ({ has: (o) => !!get()?.listen.has(o), toggle: (o) => get()?.toggleListen(o) });

function tvTrackEditor(f) {
  const tv = state.tv;
  if (!tv.plans[f.path]) tv.plans[f.path] = clone(f.plan);
  const plan = tv.plans[f.path];
  const same = tv.files.filter((o) => o !== f && JSON.stringify(o.signature) === JSON.stringify(f.signature));
  return h("div", {},
    trackEditor(plan, { defaults: f.plan, listen: listenApi(() => state.tv.scrubber), onChange: () => { tv.preview = null; autosave("tv"); } }),
    h("div", { class: "row", style: "margin-top:8px" },
      h("button", {
        disabled: !same.length, onclick: () => {
          for (const o of same) {
            const p = clone(plan);
            p.tracks.forEach((t, k) => { t.id = o.plan.tracks[k].id; });
            tv.plans[o.path] = p;
          }
          toast(`Copied to ${same.length} other title(s)`); autosave("tv"); renderTv();
        },
      }, `Use these track choices for the ${same.length} other title(s) with the same tracks`)));
}

async function addTvFiles() {
  const paths = await pickFiles({ title: "Choose a disc folder or titles" });
  if (!paths || !paths.length) return;
  toast("Reading files…");
  const files = await api("/api/tv/files", { paths });
  const known = new Set(state.tv.files.map((f) => f.path));
  state.tv.files.push(...files.filter((f) => !known.has(f.path)));
  if (!state.tv.sel && state.tv.files.length) state.tv.sel = state.tv.files[0].path;
  state.tv.preview = null;
  renderTv(); autosave("tv");
}

async function typedShow() {
  const tv = state.tv;
  const name = h("input", { type: "text", class: "grow", value: $("#show-q")?.value || tv.query || "", placeholder: "Show name" });
  const year = h("input", { type: "text", style: "width:70px", placeholder: "Year" });
  const seasons = h("input", { type: "text", class: "grow", value: "13", placeholder: "13, 13, 10" });
  const close = modal(h("div", {},
    h("h3", {}, "Type the show yourself"),
    h("p", { class: "dim" }, "For shows no database knows. Give the number of episodes in each season; you'll then match files to numbers by hand, and names will be Show S01E02.mkv with no episode title."),
    h("div", { class: "row" }, name, year),
    h("div", { class: "row", style: "margin-top:8px" }, h("span", {}, "Episodes per season"), seasons),
    h("div", { class: "row", style: "margin-top:12px" }, h("span", { class: "spacer" }),
      h("button", { onclick: () => close() }, "Cancel"),
      h("button", { class: "primary", onclick: () => guard(async () => {
        const list = seasons.value.split(/[,\s]+/).filter(Boolean).map(Number);
        if (list.some((n) => !Number.isInteger(n) || n < 1)) return toast("Use whole numbers like 13, 13, 10.", true);
        const show = await api("/api/tv/manual", { name: name.value, year: year.value, seasons: list });
        close(); await loadEpisodes(show.id); tv.preview = null; renderTv(); autosave("tv");
      }) }, "Use this show"))));
}

async function searchShow() {
  const q = $("#show-q").value.trim();
  if (!q) return;
  const res = await api(`/api/tv/search?${qs({ q })}`);
  $("#show-results").replaceChildren(...res.slice(0, 8).map((s) => h("div", {
    class: "show", onclick: () => guard(async () => { await loadEpisodes(s.id); state.tv.preview = null; renderTv(); autosave("tv"); }),
  },
    s.image ? h("img", { src: s.image }) : h("div"),
    h("div", {}, h("b", {}, s.name), h("span", { class: "dim" }, ` ${s.year || ""} ${s.network ? "· " + s.network : ""}`),
      h("div", { class: "dim", style: "font-size:12px" }, (s.summary || "").slice(0, 160))))));
  if (!res.length) toast("No shows found", true);
}

/** Drop files that were deleted or moved behind our back, so one missing file never blocks the rest. */
async function pruneMissingTv({ quiet = false } = {}) {
  const tv = state.tv;
  if (!tv?.files?.length) return;
  const { missing } = await api("/api/tv/exists", { paths: tv.files.map((f) => f.path) }).catch(() => ({ missing: [] }));
  if (!missing.length) return;
  for (const p of missing) removeTvFile(p, true);
  if (!quiet) toast(`${missing.length} file${missing.length === 1 ? " is" : "s are"} gone from disk and ${missing.length === 1 ? "was" : "were"} removed from the list.`);
  renderTv(); autosave("tv");
}

/** Take a title out of this job's list (the file on disk is left alone). */
function removeTvFile(path, silent = false) {
  const tv = state.tv;
  tv.files = tv.files.filter((f) => f.path !== path);
  delete tv.assignments[path]; delete tv.plans[path];
  if (tv.sel === path) tv.sel = tv.files[0]?.path ?? null;
  tv.preview = null;
  if (!silent) { renderTv(); autosave("tv"); }
}

async function suggest() {
  await pruneMissingTv();
  const tv = state.tv;
  const r = await api("/api/tv/suggest", { files: tv.files, show_id: tv.show.id, start_id: tv.startId });
  tv.assignments = r;
  tv.preview = null;
  renderTv(); autosave("tv");
}

async function previewTv() {
  await pruneMissingTv();
  const tv = state.tv;
  tv.preview = await api("/api/tv/preview", { show: tv.show, files: tv.files, assignments: tv.assignments, plans: tv.plans });
  renderTv();
}

function previewTable(p) {
  return h("div", { style: "margin-top:10px" },
    p.problems.length ? h("div", { class: "problems" }, ...p.problems.map((x) => h("div", {}, (x.path ? base(x.path) + ": " : "") + x.msg))) : null,
    h("table", { class: "grid" },
      h("tr", {}, h("th", {}, "Title"), h("th", {}, "Becomes"), h("th", {}, "Tracks")),
      ...p.rows.map((r) => h("tr", { class: r.skip ? "off" : "" },
        h("td", { class: "mono" }, r.name),
        h("td", { class: "mono" }, r.skip ? "(skipped)" : r.rel,
          r.exists ? h("span", { class: "bad" }, "  already exists") : null,
          r.already_done?.length ? h("span", { class: "dim" }, "  (episode done before)") : null),
        h("td", { class: "dim" }, r.tracks || "defaults")))));
}

async function applyTv() {
  await pruneMissingTv();
  const tv = state.tv;
  if (!tv.files.length) return toast("No files left to process.", true);
  await saveProject("tv", true);
  const job = await api("/api/tv/apply", { show: tv.show, files: tv.files, assignments: tv.assignments, plans: tv.plans, project_id: tv.id });
  toast(`Started: ${job.title}`);
  watchJob(job.id, async () => {
    await loadEpisodes(tv.show.id, true); tv.preview = null; renderTv();
  });
}

function historyBox() {
  const box = h("details", { style: "margin-top:12px" }, h("summary", {}, "History for this show (undo)"));
  box.addEventListener("toggle", () => guard(async () => {
    if (!box.open) return;
    const hist = await api(`/api/history?show=${state.tv.show.id}`);
    box.replaceChildren(box.firstChild, ...(hist.length ? hist.map((x) => h("div", { class: "row", style: "padding:4px 0" },
      h("span", {}, new Date(x.created * 1000).toLocaleString()),
      h("span", { class: "dim grow" }, `${x.data.items.filter((i) => i.ok).length} episode(s): `,
        x.data.items.filter((i) => i.ok).map((i) => base(i.dest)).join(", ")),
      x.undone ? h("span", { class: "dim" }, "undone") :
        h("button", { class: "small danger", onclick: () => guard(async () => {
          if (!confirm("Delete those written episode files (and put back moved originals)?")) return;
          const r = await api("/api/undo", { id: x.id });
          toast(r.log.join(" · ") || "Undone");
          await loadEpisodes(state.tv.show.id, true); renderTv();
        }) }, "Undo"))) : [h("p", { class: "dim" }, "Nothing written yet.")]));
  }));
  return box;
}

// ================================================================= MOVIE
/** A section that opens and closes; its summary line tells you what is set without opening it. */
function fold(ui, key, title, summary, body, { open = false, badge = null } = {}) {
  const d = h("details", { class: "panel fold" },
    h("summary", {}, h("span", { class: "fold-title" }, title), badge ? h("span", { class: "badge warn" }, badge) : null,
      h("span", { class: "dim fold-sum" }, summary)),
    h("div", { class: "fold-body" }, body));
  d.open = key in ui.open ? ui.open[key] : open;
  d.addEventListener("toggle", () => { ui.open[key] = d.open; });
  return d;
}

/** If the file was encoded already and has black bars baked in, fixing that means a second encode: say so. */
function reripNotice(mv) {
  const b = mv.bars;
  if (!mv.inputs.length || !mv.inputs.every((f) => f.looks_encoded) || !b?.bars || mv.ackReencode) return null;
  const f = mv.inputs[0];
  const where = b.left + b.right > b.top + b.bottom
    ? `bars at the sides (the picture is about ${b.picture_shape}:1 inside a ${shapeName(b.width / b.height)} frame)`
    : `bars at the top and bottom (the picture is about ${b.picture_shape}:1)`;
  return h("div", { class: "panel notice rerip" },
    h("h2", {}, "This file already has black bars built in"),
    h("p", {}, `It was encoded once already (${f.video_codec}, about ${f.mbps} Mbit/s) and about ${b.lost_pct}% of the frame is black: ${where}.`),
    h("p", {}, "Taking the bars off or fixing the shape means encoding a second time, which loses quality. For the best result, re-rip the disc untouched (no ARM transcode) and process that raw file here."),
    h("div", { class: "row" },
      h("button", { class: "primary", onclick: () => { mv.rerip = true; autosave("movie"); toast("Marked for re-rip. Nothing else will be changed."); renderMovie(); } },
        mv.rerip ? "Marked: I'll re-rip it" : "I'll re-rip it"),
      h("button", { onclick: () => { mv.ackReencode = true; mv.mode = "render"; mv.crop = "auto"; mv.track_plan = null; mv._draft = null; mv.audio_outputs = null; movieChanged(true); } },
        "Re-encode this file anyway (crop the bars)"),
      h("button", { onclick: () => { mv.ackReencode = true; renderMovie(); } }, "Keep the bars, just clean up")));
}

function fetchBars(mv) {
  const path = mv.inputs[0]?.path;
  if (mv.barsFor !== path) { mv.bars = undefined; mv.barsFor = path; mv.ackReencode = false; }
  if (mv.bars !== undefined || !path || !mv.inputs.every((f) => f.looks_encoded)) return;
  mv.bars = null;                                  // looking
  api(`/api/movie/bars?${qs({ path })}`).then((b) => { if (mv.barsFor === path) { mv.bars = b; if (currentTab() === "movie") renderMovie(); } })
    .catch(() => { mv.bars = { bars: false }; });
}

function renderMovie() {
  const mv = state.movie;
  const root = $("#tab-movie");
  const scrubHost = h("div");

  const srcPanel = h("div", { class: "panel" },
    h("h2", {}, "Source",
      h("span", { class: "spacer" }),
      h("button", { class: "small", onclick: () => guard(addMovieFiles) }, "Add disc file(s)…")),
    mv.inputs.length ? h("table", { class: "grid" },
      ...mv.inputs.map((f, k) => h("tr", {},
        h("td", { class: "narrow" }, `Disc ${k + 1}`),
        h("td", { class: "mono" }, base(f.path)),
        h("td", { class: "narrow" }, fmt(f.duration, false)),
        h("td", { class: "narrow" },
          h("button", { class: "small", disabled: k === 0, onclick: () => { [mv.inputs[k - 1], mv.inputs[k]] = [mv.inputs[k], mv.inputs[k - 1]]; movieChanged(true); } }, "↑"),
          h("button", { class: "small", onclick: () => { mv.inputs.splice(k, 1); movieChanged(true); } }, "✕")))))
      : h("p", { class: "dim" }, "Add the raw MakeMKV rip(s) in disc order. For 'render' start from the untouched rip; for lossless cleanup an already-encoded file is fine."),
    mv.inputs.length && mv.mode === "render" && mv.inputs.every((f) => f.looks_encoded) ? h("div", { class: "problems", style: "margin-top:8px" },
      h("div", {}, `These look already encoded (${mv.inputs[0].video_codec}, about ${mv.inputs[0].mbps} Mbit/s). Encoding them again takes a long time and costs a little quality.`),
      h("button", { class: "small", style: "margin-top:6px", onclick: () => { mv.mode = "lossless"; mv.track_plan = null; mv._draft = null; mv.audio_outputs = null; movieChanged(true); } },
        "Keep the video as is (no re-encode)")) : null,
    h("div", { class: "row", style: "margin-top:8px" },
      h("span", {}, "Title"), h("input", { type: "text", value: mv.title, class: "grow", onchange: (e) => { mv.title = e.target.value; movieChanged(); } }),
      h("span", {}, "Year"), h("input", { type: "text", value: mv.year, style: "width:70px", onchange: (e) => { mv.year = e.target.value; movieChanged(); } }),
      h("button", { class: "small", onclick: () => guard(tmdbLookup) }, "Look up name…")));

  const cutPanel = h("div", { class: "panel" },
    h("h2", {}, "Preview and cuts",
      h("span", { class: "dim" }, "red = removed · yellow ticks = chapters · dashed = next disc")),
    mv.inputs.length ? scrubHost : h("p", { class: "dim" }, "Add a disc first."),
    mv.cuts.length ? h("table", { class: "grid", style: "margin-top:10px" },
      h("tr", {}, h("th", {}, "#"), h("th", {}, "Cut from (first frame removed)"), h("th", {}, "Resume at (first frame kept)"), h("th", {}, "Length"), h("th", {})),
      ...mv.cuts.map((c, k) => h("tr", {},
        h("td", { class: "narrow" }, k + 1),
        h("td", {}, h("input", { type: "text", class: "mono", value: fmt(c.start), onchange: (e) => { const v = parseTime(e.target.value); if (v !== null) { c.start = v; movieChanged(); } } }),
          h("button", { class: "small", onclick: () => mv.scrubber?.seek(c.start) }, "go")),
        h("td", {}, h("input", { type: "text", class: "mono", value: fmt(c.end), onchange: (e) => { const v = parseTime(e.target.value); if (v !== null) { c.end = v; movieChanged(); } } }),
          h("button", { class: "small", onclick: () => mv.scrubber?.seek(c.end) }, "go")),
        h("td", { class: "narrow" }, fmt(c.end - c.start)),
        h("td", { class: "narrow" }, h("button", { class: "small danger", onclick: () => { mv.cuts.splice(k, 1); movieChanged(); } }, "Remove")))))
      : null);

  const presetSel = h("select", { onchange: (e) => { mv.preset = e.target.value; movieChanged(); } },
    h("option", { value: "" }, "Auto (SD/HD preset from Settings)"));
  api("/api/presets").then((ps) => ps.forEach((p) => presetSel.append(h("option", { value: p.path, selected: mv.preset === p.path, title: p.describe }, p.name))));

  mv.ui ||= { open: {} };
  fetchBars(mv);
  const outPanel = h("div", { class: "panel" },
    h("h2", {}, "What should happen to the video?"),
    h("div", { class: "form-grid" },
      h("span", {}, "Mode"),
      h("div", { class: "row" },
        h("label", { class: "inline" }, h("input", { type: "radio", name: "mode", checked: mv.mode === "render", onchange: () => { mv.mode = "render"; mv.track_plan = null; mv._draft = null; mv.audio_outputs = null; movieChanged(true); } }), "Re-encode with a HandBrake preset (frame-exact cuts)"),
        h("label", { class: "inline" }, h("input", { type: "radio", name: "mode", checked: mv.mode === "lossless", onchange: () => { mv.mode = "lossless"; mv.track_plan = null; mv._draft = null; mv.audio_outputs = null; movieChanged(true); } }), "Keep the video as is, no re-encode (tracks, names, chapters, cuts at keyframes)")),
      mv.mode === "render" ? [
        h("span", {}, "Preset"), presetSel,
        h("span", {}, "Speed"),
        h("select", { onchange: (e) => { mv.speed = e.target.value; movieChanged(); } },
          ...[["", "As the preset says"], ["ultrafast", "ultrafast (quick test)"], ["medium", "medium"], ["slow", "slow"], ["slower", "slower"]].map(([v, t]) => h("option", { value: v, selected: mv.speed === v }, t))),
      ] : []));

  const shapeSum = `${mv.aspect ? "shown as " + mv.aspect : "shape as in the source"}${mv.mode === "render" ? ", crop: " + ({ preset: "as the preset says", auto: "detect", none: "none" }[mv.crop] || mv.crop) : ""}`;
  const picturePanel = fold(mv.ui, "picture", "Picture: shape and black bars", shapeSum,
    h("div", { class: "form-grid" },
      h("span", {}, "Picture shape"), shapeControls(mv),
      mv.mode === "render" ? [
        h("span", {}, "Crop black bars"),
        h("select", { onchange: (e) => { mv.crop = e.target.value; movieChanged(); } },
          ...[["preset", "As the preset says"], ["auto", "Detect automatically"], ["none", "Don't crop"]].map(([v, t]) => h("option", { value: v, selected: mv.crop === v }, t)))]
        : [h("span", {}, "Crop black bars"), h("span", { class: "dim" }, "Cropping needs a re-encode. Switch the choice above to re-encode if you want it.")]),
    { open: !!mv.aspect || (mv.bars?.bars && !mv.ackReencode), badge: mv.bars?.bars ? "black bars found" : null });

  const draft = () => mv._draft ||= clone(mv.inputs[0].plan);
  const keptAudio = (mv.track_plan || mv.inputs[0]?.plan)?.tracks?.filter((t) => t.keep && t.type === "audio").length ?? 0;
  const keptSubs = (mv.track_plan || mv.inputs[0]?.plan)?.tracks?.filter((t) => t.keep && t.type === "subtitles").length ?? 0;
  const trackPanel = fold(mv.ui, "tracks", "Tracks: listen and choose what to keep", mv.inputs.length ? `${keptAudio} audio, ${keptSubs} subtitle track${keptSubs === 1 ? "" : "s"} kept` : "", h("div", {},
    !mv.inputs.length ? h("p", { class: "dim" }, "Add a source file to see its tracks.")
      : mv.plan ? movieTrackEditors()
      : h("div", {}, h("p", { class: "dim", style: "font-size:12px" }, "Press play on the preview, then use 🔈 hear to listen to each audio track and untick the ones you don't want."),
          trackEditor(mv.track_plan || draft(), { defaults: mv.inputs[0].plan, listen: listenApi(() => state.movie.scrubber),
            onChange: (p) => { mv.track_plan = p; mv.defaultTrackPlan ||= clone(mv.inputs[0].plan); autosave("movie"); } }))), { open: true });

  const planPanel = h("div", { class: "panel" },
    h("h2", {}, "Plan and start"),
    h("div", { class: "row" },
      h("button", { disabled: !mv.inputs.length, onclick: () => guard(planMovie) }, "Check plan"),
      h("button", { class: "primary", disabled: !mv.plan, onclick: () => guard(runMovie) }, mv.mode === "render" ? "Start encode" : "Start remux")),
    mv.plan ? planView(mv.plan) : null);

  root.replaceChildren(reripNotice(mv) || document.createComment(""),
    h("div", { class: "cols" }, h("div", {}, srcPanel, cutPanel), h("div", {}, outPanel, picturePanel, trackPanel, planPanel)));

  if (mv.inputs.length) {
    const prev = mv.scrubber?.t;
    const hadFocus = mv.scrubber?.root.contains(document.activeElement);
    const muted = mv.scrubber?.muted;
    mv.scrubber = new Scrubber(mv.inputs.map((f) => ({ path: f.path, duration: f.duration })), {
      markButtons: true,
      shape: movieShape,
      muted,
      skipCuts: mv.scrubber ? mv.scrubber.skipCuts : true,
      listen: mv.listen, onListen: (l) => { mv.listen = l; },
      start: prev,
      cuts: () => mv.cuts,
      chapters: () => mv.plan?.chapters_in || joinedChapters(),
      onCut: (c) => { mv.cuts.push(c); mv.cuts.sort((a, b) => a.start - b.start); movieChanged(); },
    });
    scrubHost.append(mv.scrubber.el);
    if (hadFocus) mv.scrubber.root.focus({ preventScroll: true });
  }
}

function shapeControls(mv) {
  const v = mv.inputs[0]?.video;
  const named = SHAPES.some(([n]) => n === mv.aspect);
  const sel = h("select", { onchange: (e) => { mv.aspect = e.target.value; if (!mv.aspect) mv.aspect_square = false; movieChanged(); } },
    h("option", { value: "", selected: !mv.aspect }, "Keep as in the source"),
    ...SHAPES.map(([n]) => h("option", { value: n, selected: mv.aspect === n }, n)),
    !named && mv.aspect ? h("option", { value: mv.aspect, selected: true }, `Custom (${mv.aspect})`) : null);
  const custom = h("input", { type: "text", style: "width:90px", placeholder: "or type, e.g. 1.78", value: named ? "" : (mv.aspect || ""),
    onchange: (e) => {
      const t = e.target.value.trim();
      if (t && parseShape(t) === null) return toast("Use a shape like 16:9, 4:3 or 2.35.", true);
      mv.aspect = t; if (!t) mv.aspect_square = false; movieChanged();
    } });
  const note = v && v.width
    ? `Source: ${v.width}×${v.height} stored, shown as ${shapeName((v.display_width || v.width) / (v.display_height || v.height))}. `
    : "";
  return h("div", {},
    h("div", { class: "row" }, sel, custom,
      mv.mode === "render" && mv.aspect ? h("label", { class: "inline" },
        h("input", { type: "checkbox", checked: !!mv.aspect_square, onchange: (e) => { mv.aspect_square = e.target.checked; movieChanged(); } }),
        "Resize to square pixels") : null),
    h("div", { class: "dim", style: "font-size:12px;margin-top:4px" },
      note + "The picture shape you choose is for the final picture (after cropping). The preview on the left shows it at that shape, so people should look natural. " +
      (mv.mode === "lossless" ? "Lossless mode only changes the display flag." : "Without 'square pixels' only the display flag changes, so nothing is stretched or blurred.")));
}

function joinedChapters() {
  const out = []; let off = 0;
  for (const f of state.movie.inputs) { for (const c of f.chapters || []) out.push({ time: off + c.time, title: c.title }); off += f.duration; }
  return out;
}

function movieChanged(rerenderAll = false) {
  state.movie.plan = null;
  autosave("movie");
  renderMovie();
}

async function addMovieFiles() {
  const paths = await pickFiles({ title: "Choose the disc file(s) in order", folders: false });
  if (!paths || !paths.length) return;
  for (const p of paths) state.movie.inputs.push(await api(`/api/probe?${qs({ path: p })}`));
  if (!state.movie.title) {
    const first = state.movie.inputs[0].path;
    let stem = base(first).replace(/\.[^.]+$/, "");
    // ARM / MakeMKV names files title_t00 etc.; the folder holds the movie name then.
    if (/^(title_?t?\d+|disc\s*\d+|[A-Z0-9_]+_t\d+)$/i.test(stem)) stem = base(first.slice(0, first.length - base(first).length - 1));
    const m = stem.match(/^(.*?)(?:\s*\((\d{4})\))?$/);
    state.movie.title = m[1].replace(/[_.]/g, " ").trim();
    if (m[2]) state.movie.year = m[2];
  }
  movieChanged(true);
}

// Ask the server / TMDB / OMDb for a movie name, or let the user simply type one.
// Resolves {title, year, tmdb_id} or null.
function lookupName(title0 = "", year0 = "", { what = "movie" } = {}) {
  return new Promise((resolve) => {
    const body = h("div", { class: "browser" });
    const note = h("p", { class: "dim" });
    const q = h("input", { type: "text", class: "grow", value: title0, placeholder: "Type the title" });
    const y = h("input", { type: "text", style: "width:70px", value: year0, placeholder: "Year" });
    const src = h("select", { class: what === "show" ? "hidden" : "" }, h("option", { value: "" }, "Auto"));
    const finish = (v) => { close(); resolve(v); };
    const close = modal(h("div", {},
      h("h3", {}, `Name this ${what}`),
      h("div", { class: "row" }, q, y, src, h("button", { class: "primary", onclick: () => guard(search) }, "Search")),
      note, body,
      h("p", { class: "dim", style: "font-size:11px" }, "Lookup is optional: the name can always be typed. Movie data may come from TMDB. This application uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB."),
      h("div", { class: "row" },
        h("button", { onclick: () => finish({ title: q.value.trim(), year: y.value.trim() }) }, "Use what I typed"),
        h("span", { class: "spacer" }), h("button", { onclick: () => finish(null) }, "Cancel"))));
    q.addEventListener("keydown", (e) => { if (e.key === "Enter") guard(search); });
    const names = { server: "My server", tmdb: "TMDB", omdb: "OMDb" };

    async function search() {
      body.replaceChildren(); note.textContent = "Searching…";
      let r;
      if (what === "show") {   // shows come from TVmaze: no key needed
        try {
          const res = await api(`/api/tv/search?${qs({ q: q.value })}`);
          note.textContent = res.length ? "Matches from TVmaze:" : "No matches on TVmaze. Try fewer words, or use what you typed.";
          body.replaceChildren(...res.slice(0, 8).map((s) => h("div", { class: "entry", onclick: () => finish({ title: s.name, year: s.year || "" }) },
            h("b", {}, `${s.name} (${s.year || "?"})`), h("span", { class: "dim" }, s.network ? `  ${s.network}` : ""))));
        } catch (e) { note.textContent = `${e.message} You can still use what you typed.`; }
        return;
      }
      try { r = await api(`/api/movie/search?${qs({ q: q.value, year: y.value, source: src.value })}`); }
      catch (e) { note.textContent = `${e.message} You can still use what you typed.`; return; }
      const have = new Set([...src.options].map((o) => o.value));
      for (const s of r.available) if (!have.has(s)) src.append(h("option", { value: s }, names[s]));
      note.textContent = r.results.length ? `Matches from ${names[r.source]}:` : `No matches from ${names[r.source]}. Try fewer words, or use what you typed.`;
      body.replaceChildren(...r.results.map((m) => h("div", { class: "entry", style: "display:flex;gap:10px;align-items:flex-start",
        onclick: () => finish({ title: m.title, year: m.year, tmdb_id: m.tmdb_id || null }) },
        m.poster ? h("img", { src: m.poster, style: "width:46px;border-radius:3px" }) : h("span", { style: "width:46px" }),
        h("div", {}, h("b", {}, `${m.title} (${m.year || "?"})`), h("div", { class: "dim" }, (m.overview || "").slice(0, 160))))));
    }
    if (title0) guard(search); else q.focus();
  });
}

async function tmdbLookup() {
  const mv = state.movie;
  const r = await lookupName(mv.title, mv.year);
  if (!r) return;
  mv.title = r.title; mv.year = r.year; mv.tmdb_id = r.tmdb_id || null;
  movieChanged(true);
}

function moviePayload() {
  const mv = state.movie;
  return { inputs: mv.inputs.map((f) => f.path), cuts: mv.cuts, mode: mv.mode, preset: mv.preset, crop: mv.crop, aspect: mv.aspect || "", aspect_square: !!mv.aspect_square,
           speed: mv.speed, title: mv.title, year: mv.year, track_plan: mv.track_plan, audio_outputs: mv.audio_outputs };
}

async function planMovie() {
  const mv = state.movie;
  toast(mv.mode === "render" && (mv.crop === "auto" || mv.crop === "preset") ? "Checking plan (black-bar detection can take a few seconds)…" : "Checking plan…");
  mv.plan = await api("/api/movie/plan", moviePayload());
  if (!mv.track_plan) { mv.track_plan = mv.plan.track_plan; mv.defaultTrackPlan = clone(mv.plan.track_plan); }
  if (mv.mode === "render" && !mv.audio_outputs) mv.audio_outputs = mv.plan.audio_outputs;
  autosave("movie");
  renderMovie();
}

function movieTrackEditors() {
  const mv = state.movie;
  const replan = () => { mv.plan = Object.assign(mv.plan, { stale: true }); autosave("movie"); };
  const parts = [trackEditor(mv.track_plan, { defaults: mv.defaultTrackPlan, onChange: replan, listen: listenApi(() => state.movie.scrubber) })];
  if (mv.mode === "render") {
    parts.unshift(h("p", { class: "dim", style: "font-size:12px" },
      "Source tracks from the rip. A kept audio track is the source for the encoded audio below."));
    parts.push(h("h3", { style: "font-size:13px;margin:14px 0 6px" }, "Encoded audio tracks (in this order)"),
      audioOutputsEditor(mv.audio_outputs || [], replan),
      h("button", { class: "small", style: "margin-top:6px", onclick: () => { mv.audio_outputs = null; guard(planMovie); } }, "Rebuild from preset"));
  }
  return h("div", {}, ...parts);
}

function planView(p) {
  return h("div", { style: "margin-top:10px" },
    p.stale ? h("div", { class: "problems" }, h("div", {}, "Tracks changed - press 'Check plan' again to confirm.")) : null,
    h("div", {}, h("b", {}, "Output: "), h("span", { class: "mono" }, p.output), p.exists ? h("span", { class: "bad" }, "  (already exists - will be replaced)") : null),
    h("div", {}, h("b", {}, "Length: "), `${fmt(p.out_duration)} (removed ${fmt(p.joined.total - p.out_duration)})`),
    p.profile ? h("div", {}, h("b", {}, "Encode: "), p.profile) : null,
    p.crop ? h("div", {}, h("b", {}, "Crop: "), `${p.source_size[0]}x${p.source_size[1]} → ${p.crop[0]}x${p.crop[1]}`) : null,
    p.warnings?.length ? h("div", { class: "problems" }, ...p.warnings.map((w) => h("div", {}, w))) : null,
    h("h3", { style: "font-size:13px;margin:12px 0 6px" }, `Chapters (${p.chapters_out.length})`),
    h("table", { class: "grid" },
      h("tr", {}, h("th", {}, "New time"), h("th", {}, "Title"), h("th", {}, "Was at")),
      ...p.chapters_out.map((c) => h("tr", {},
        h("td", { class: "mono" }, fmt(c.time)), h("td", {}, c.title),
        h("td", { class: "mono dim" }, fmt(c.from), c.moved ? " (was inside a cut → moved to the cut point)" : "")))),
    h("details", { style: "margin-top:8px" }, h("summary", {}, "Full plan text"), h("pre", { class: "log" }, p.text)));
}

async function runMovie() {
  const mv = state.movie;
  if (mv.plan.exists && !confirm("The output file already exists. Replace it?")) return;
  await saveProject("movie", true);
  const job = await api("/api/movie/run", Object.assign(moviePayload(), { overwrite: mv.plan.exists }));
  toast(`Started: ${job.title} - see Jobs`);
  watchJob(job.id);
}

// ================================================================= JOBS
const watchers = new Map();
function watchJob(id, onDone) { watchers.set(id, onDone || null); pollJobs(); }

async function pollJobs() {
  const jobs = await api("/api/jobs").catch(() => []);
  const active = jobs.filter((j) => j.status === "running" || j.status === "queued").length;
  const badge = $("#jobs-badge");
  badge.textContent = active; badge.classList.toggle("hidden", !active);
  for (const j of jobs) {
    if (watchers.has(j.id) && !["running", "queued"].includes(j.status)) {
      const cb = watchers.get(j.id); watchers.delete(j.id);
      toast(`${j.title}: ${j.status}`, j.status === "failed");
      cb?.(j);
    }
  }
  if (currentTab() === "jobs") renderJobs(jobs);
  clearTimeout(pollJobs._t);
  pollJobs._t = setTimeout(pollJobs, active || currentTab() === "jobs" ? 1500 : 6000);
}

const jobCards = new Map();       // job id -> {root, ...parts}; updated in place so nothing flickers or loses its place
const clock = (sec) => { sec = Math.max(0, Math.round(sec)); const hh = Math.floor(sec / 3600), mm = Math.floor(sec / 60) % 60; return hh ? `${hh}h ${String(mm).padStart(2, "0")}m` : mm ? `${mm}m ${String(sec % 60).padStart(2, "0")}s` : `${sec}s`; };

function makeJobCard(j) {
  const c = { logLen: -1 };
  c.title = h("b", {});
  c.status = h("span", {});
  c.stage = h("span", { class: "dim" });
  c.cancel = h("button", { class: "small danger", onclick: () => api("/api/jobs/cancel", { id: j.id }).then(pollJobs) }, "Cancel");
  c.fill = h("div", {});
  c.bar = h("div", { class: "bar" }, c.fill);
  c.timing = h("div", { class: "dim" });
  c.last = h("div", { class: "dim mono" });
  c.pre = h("pre", { class: "log" }, "");
  c.det = h("details", {}, h("summary", {}, "Log"), c.pre);
  c.det.addEventListener("toggle", () => { c.logLen = -1; if (c.det.open) refreshLog(j.id, c, true); });
  c.root = h("div", { class: "job" },
    h("div", { class: "row" }, c.title, c.status, h("span", { class: "spacer" }), c.stage, c.cancel),
    c.bar, c.timing, c.last, c.det);
  return c;
}

async function refreshLog(id, c, force = false) {
  const d = await api(`/api/job?id=${id}`).catch(() => null);
  if (!d || (!force && d.log.length === c.logLen)) return;
  const atEnd = c.pre.scrollHeight - c.pre.scrollTop - c.pre.clientHeight < 30 || c.logLen < 0;
  c.logLen = d.log.length;
  c.pre.textContent = d.log.join("\n");
  if (atEnd) c.pre.scrollTop = c.pre.scrollHeight;       // follow the end unless you scrolled up to read
}

function renderJobs(jobs) {
  const root = $("#tab-jobs");
  let panel = root.firstElementChild;
  if (!panel?.classList.contains("jobs-panel")) {
    panel = h("div", { class: "panel jobs-panel" }, h("h2", {}, "Jobs"), h("p", { class: "dim empty-note" }, "Nothing has run yet."));
    root.replaceChildren(panel);
    jobCards.clear();
  }
  panel.querySelector(".empty-note").classList.toggle("hidden", jobs.length > 0);
  const ids = new Set(jobs.map((j) => j.id));
  for (const [id, c] of jobCards) if (!ids.has(id)) { c.root.remove(); jobCards.delete(id); }
  let prev = panel.querySelector(".empty-note");
  for (const j of jobs) {
    let c = jobCards.get(j.id);
    if (!c) { c = makeJobCard(j); jobCards.set(j.id, c); }
    if (prev.nextElementSibling !== c.root) prev.after(c.root);       // keeps the DOM node (and any open log) where it is
    prev = c.root;
    const active = j.status === "running" || j.status === "queued";
    c.title.textContent = j.title;
    c.status.textContent = j.status;
    c.status.className = j.status === "failed" ? "bad" : j.status === "done" ? "ok" : "dim";
    c.stage.textContent = j.stage || "";
    c.cancel.classList.toggle("hidden", !active);
    c.bar.classList.toggle("indet", j.status === "running" && j.progress === null);
    c.fill.style.width = `${((j.progress ?? 0) * 100).toFixed(1)}%`;
    const bits = [];
    if (j.progress !== null && active) bits.push(`${(j.progress * 100).toFixed(0)}%`);
    if (j.elapsed) bits.push(`${active ? "running" : "took"} ${clock(j.elapsed)}`);
    if (j.eta) bits.push(`about ${clock(j.eta)} left`);
    c.timing.textContent = bits.join(" · ");
    c.last.textContent = j.last;
    if (c.det.open && j.log_len !== c.logLen) refreshLog(j.id, c);
  }
}

// ================================================================= SETTINGS
function metadataPanel(s) {
  const f = {};
  const secret = (key, label) => {
    f[key] = h("input", { type: "password", autocomplete: "off", value: "",
      placeholder: s[key + "_set"] ? "saved (leave blank to keep it)" : label });
    return h("div", { class: "row", style: "flex:1" }, f[key],
      s[key + "_set"] ? h("button", { class: "small", onclick: () => guard(async () => { await api("/api/settings", { [key + "_clear"]: true }); toast("Removed"); renderSettings(); }) }, "Remove") : null);
  };
  const save = async () => {
    const body = { metadata_source: f.src.value, server_type: f.type.value, server_url: f.url.value.trim() };
    for (const k of ["server_key", "tmdb_key", "omdb_key"]) body[k] = f[k].querySelector("input").value.trim();
    state.settings = await api("/api/settings", body);
  };
  const test = (source) => guard(async () => { await save(); const r = await api("/api/metadata/test", { source }); toast(r.message); });
  f.src = h("select", {}, ...[["auto", "Automatic: my server, then TMDB, then OMDb"], ["server", "My server"], ["tmdb", "TMDB"], ["omdb", "OMDb"]]
    .map(([v, t]) => h("option", { value: v, selected: s.metadata_source === v }, t)));
  f.type = h("select", {}, h("option", { value: "jellyfin", selected: s.server_type === "jellyfin" }, "Jellyfin"),
    h("option", { value: "emby", selected: s.server_type === "emby" }, "Emby"));
  f.url = h("input", { type: "text", value: s.server_url, placeholder: "http://192.168.1.20:8096" });
  f.server_key = secret("server_key", "Dashboard → API Keys → new key");
  f.tmdb_key = secret("tmdb_key", "optional: your own TMDB key or read token");
  f.omdb_key = secret("omdb_key", "optional: your own OMDb key");
  return h("div", { style: "margin-top:18px" },
    h("h3", { style: "font-size:13px" }, "Name lookup"),
    h("p", { class: "dim" }, "Reelbench can find proper movie names by asking your own media server (no extra key), or with a free TMDB or OMDb key of your own. All of it is optional: names can always be typed. Keys stay on this computer and are never sent back to the browser."),
    h("div", { class: "form-grid" },
      h("span", {}, "Use"), f.src,
      h("span", {}, "My media server"), h("div", { class: "row" }, f.type, f.url),
      h("span", {}, "Server API key"), f.server_key,
      h("span", {}, "TMDB key"), f.tmdb_key,
      h("span", {}, "OMDb key"), f.omdb_key),
    h("div", { class: "row", style: "margin-top:8px" },
      h("button", { class: "small", onclick: () => guard(async () => { await save(); toast("Saved"); renderSettings(); }) }, "Save lookup settings"),
      h("button", { class: "small", onclick: () => test("server") }, "Test server"),
      h("button", { class: "small", onclick: () => test("tmdb") }, "Test TMDB"),
      h("button", { class: "small", onclick: () => test("omdb") }, "Test OMDb"),
      h("button", { class: "small", onclick: () => guard(async () => { await api("/api/tmdb/clear", {}); toast("TMDB cache cleared"); }) }, "Clear TMDB cache")),
    h("p", { class: "dim", style: "font-size:12px" }, "Plex has no name-lookup API, so with Plex use a TMDB/OMDb key or type names yourself; the naming Plex expects is the same."));
}

async function renderSettings() {
  const s = await api("/api/settings");
  const st = await api("/api/status");
  state.settings = s;
  const f = {};
  const field = (key, el) => { f[key] = el; return el; };
  $("#tab-settings").replaceChildren(h("div", { class: "panel" }, h("h2", {}, "Settings"),
    h("div", { class: "form-grid" },
      h("span", {}, "Folders I may open"), field("roots", h("textarea", {}, s.roots.join("\n"))),
      h("span", {}, "TV library folder"), field("tv_library", h("input", { type: "text", value: s.tv_library, placeholder: "/media/TV Shows" })),
      h("span", {}, "Movie library folder"), field("movie_library", h("input", { type: "text", value: s.movie_library, placeholder: "/media/Movies" })),
      h("span", {}, "Audio languages"), field("audio_languages", h("input", { type: "text", value: s.audio_languages.join(", ") })),
      h("span", {}, "Subtitle languages"), field("subtitle_languages", h("input", { type: "text", value: s.subtitle_languages.join(", ") })),
      h("span", {}, "After writing an episode"), field("after_success", h("select", {},
        h("option", { value: "keep", selected: s.after_success === "keep" }, "Leave the original title where it is"),
        h("option", { value: "move", selected: s.after_success === "move" }, "Move the original into a _processed folder"))),
      h("span", {}, "SD preset"), field("preset_sd", h("input", { type: "text", value: s.preset_sd })),
      h("span", {}, "HD preset"), field("preset_hd", h("input", { type: "text", value: s.preset_hd })),
      h("span", {}, "Fake widescreen preset"), field("preset_fakewide", h("input", { type: "text", value: s.preset_fakewide }))),
    h("div", { class: "row", style: "margin-top:12px" },
      h("button", { class: "primary", onclick: () => guard(async () => {
        const list = (v) => v.split(/[,\n]/).map((x) => x.trim()).filter(Boolean);
        state.settings = await api("/api/settings", {
          roots: list(f.roots.value), tv_library: f.tv_library.value.trim(), movie_library: f.movie_library.value.trim(),
          audio_languages: list(f.audio_languages.value), subtitle_languages: list(f.subtitle_languages.value),
          after_success: f.after_success.value, preset_sd: f.preset_sd.value.trim(), preset_hd: f.preset_hd.value.trim(),
          preset_fakewide: f.preset_fakewide.value.trim(),
        });
        toast("Settings saved");
      }) }, "Save settings")),
    metadataPanel(s),
    h("h3", { style: "font-size:13px;margin-top:18px" }, "Tools found"),
    h("div", {}, ...Object.entries(st.tools).map(([k, v]) => h("span", { class: v ? "ok" : "bad", style: "margin-right:14px" }, `${v ? "✔" : "✘"} ${k}`))),
    st.tools.mkvmerge ? null : h("p", { class: "problems" }, "MKVToolNix isn't installed: DVD subtitles and lossless cuts need it.")));
}


// ================================================================= inbox (watched folder)
state.inbox = { data: null, open: new Set(), openFiles: new Set(), summaries: {}, filter: "", extras: new Set(),
                names: {}, sel: {}, wizard: null, preview: null, lastUndo: null, timer: null };
const bareTitle = (t) => t.replace(/\s*\(.*$/, "").trim();
const gb = (n) => n >= 1e9 ? `${(n / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(n / 1e6))} MB`;
const dur = (t) => { t = Math.round(t); const hh = Math.floor(t / 3600), mm = Math.floor(t / 60) % 60; return hh ? `${hh}h ${String(mm).padStart(2, "0")}m` : `${mm}m ${String(t % 60).padStart(2, "0")}s`; };
function inboxName(g) { return state.inbox.names[g.key] ||= { title: bareTitle(g.title), year: g.year ? String(g.year) : "" }; }
const inboxPaths = (g) => state.inbox.sel[g.key] || [];
const isSource = (f) => f.role === "rip" || f.role === "main";

async function loadLibrary(path, { quiet = false } = {}) {
  const ib = state.inbox;
  const d = await api(`/api/library?${qs(path ? { path } : {})}`);
  if (!quiet || !ib.data || ib.data.sig !== d.sig || ib.data.root !== d.root) {
    for (const g of d.groups) if (!(g.key in ib.sel)) ib.sel[g.key] = [...g.candidates];
    ib.data = d;
    if (state.settings) state.settings.inbox = d.root;
    return true;
  }
  return false;
}

async function chooseWatch() {
  const p = await pickFiles({ title: "Choose the folder to watch", folders: true, multi: false });
  if (!p || !p[0]) return;
  state.inbox.data = null; state.inbox.sel = {};
  await loadLibrary(p[0]);
  renderInbox();
}

function startInboxTimer() {
  clearInterval(state.inbox.timer);
  state.inbox.timer = setInterval(async () => {
    if (currentTab() !== "inbox" || !state.inbox.data?.root || state.inbox.wizard || document.activeElement?.tagName === "INPUT") return;
    try { if (await loadLibrary(null, { quiet: true })) renderInbox(); } catch (_) { /* folder may be offline */ }
  }, 20000);
}

async function sendToMovie(g) {
  const paths = inboxPaths(g);
  if (!paths.length) return toast("Tick the disc files first.", true);
  const mv = newMovie();
  const nm = inboxName(g);
  mv.title = nm.title; mv.year = nm.year;
  for (const p of paths) mv.inputs.push(await api(`/api/probe?${qs({ path: p })}`));
  if (mv.inputs.length && mv.inputs.every((f) => f.looks_encoded)) mv.mode = "lossless";
  state.movie = mv;
  showTab("movie");
}

async function sendToTv(g) {
  const paths = inboxPaths(g);
  if (!paths.length) return toast("Tick the episode files first.", true);
  toast("Reading files…");
  const tv = newTv();
  tv.name = inboxName(g).title; tv.query = tv.name;
  tv.files = await api("/api/tv/files", { paths });
  if (tv.files.length) tv.sel = tv.files[0].path;
  state.tv = tv;
  showTab("tv");
}

function renderInbox() {
  const root = $("#tab-inbox");
  const ib = state.inbox, d = ib.data;
  if (ib.wizard) return renderWizard(root);
  if (!d || !d.root) {
    root.replaceChildren(h("div", { class: "panel empty" },
      h("h2", {}, "Choose a folder to watch"),
      h("p", { class: "dim" }, "Pick the folder where ARM puts your rips. Reelbench lists your movies and shows from it and never changes anything unless you ask."),
      h("button", { class: "primary", onclick: () => guard(chooseWatch) }, "Choose folder…")));
    return;
  }
  const f = ib.filter.trim().toLowerCase();
  const match = (g) => !f || g.title.toLowerCase().includes(f);
  const sorted = d.groups.filter((g) => g.kind === "movie" || g.kind === "show");
  const unsorted = d.groups.filter((g) => g.kind !== "movie" && g.kind !== "show");
  const movies = sorted.filter((g) => g.kind === "movie" && match(g));
  const shows = sorted.filter((g) => g.kind === "show" && match(g));

  root.replaceChildren(...[
    h("div", { class: "panel" },
      h("div", { class: "row" },
        h("span", { class: "dim" }, "Watching"), h("b", { class: "mono grow" }, d.root),
        h("button", { class: "small", onclick: () => guard(async () => { await loadLibrary(null); renderInbox(); toast("Rescanned"); }) }, "Rescan"),
        h("button", { class: "small", onclick: () => guard(chooseWatch) }, "Change…"))),
    ib.lastUndo ? h("div", { class: "panel notice" }, h("div", { class: "row" },
      h("span", { class: "grow" }, "Folders were tidied."),
      h("button", { class: "small", onclick: () => guard(async () => {
        const r = await api("/api/undo", { id: ib.lastUndo }); ib.lastUndo = null;
        await loadLibrary(null); renderInbox(); toast(r.log.join("; ") || "Undone");
      }) }, "Undo"),
      h("button", { class: "small", onclick: () => { ib.lastUndo = null; renderInbox(); } }, "Dismiss"))) : null,
    unsorted.length || d.containers.some((c) => c.kind == null && c.videos) ? h("div", { class: "panel notice" },
      h("div", { class: "row" },
        h("span", { class: "grow" }, `${unsorted.length} title${unsorted.length === 1 ? "" : "s"} aren't sorted into movies or shows yet.`),
        h("button", { class: "primary", onclick: () => { ib.wizard = { step: 1 }; renderInbox(); } }, "Sort them…"))) : null,
    h("div", { class: "row", style: "margin-bottom:10px" },
      h("input", { type: "text", class: "grow", placeholder: "Filter…", value: ib.filter,
        oninput: (e) => { ib.filter = e.target.value; const pos = e.target.selectionStart; renderInbox(); const i = $("#tab-inbox input[placeholder='Filter…']"); i.focus(); i.setSelectionRange(pos, pos); } })),
    section("Movies", movies), section("Shows", shows),
    sorted.length ? null : h("p", { class: "dim" }, "Nothing sorted yet.")].filter(Boolean));
}

function section(label, list) {
  return h("div", { class: "panel" },
    h("h2", {}, label, h("span", { class: "badge" }, String(list.length))),
    list.length ? h("div", { class: "tlist" }, ...list.map(titleRow)) : h("p", { class: "dim" }, "None."));
}

function lengthOf(g) {
  const ss = g.candidates.map((p) => state.inbox.summaries[p]);
  return ss.every((x) => x && !x.error) ? ss.reduce((a, x) => a + x.duration, 0) : 0;
}

function titleRow(g) {
  const ib = state.inbox, open = ib.open.has(g.key);
  const toggle = () => { open ? ib.open.delete(g.key) : ib.open.add(g.key); renderInbox(); };
  const discs = g.candidates.length;
  return h("div", { class: "trow" },
    h("div", { class: "thead", onclick: toggle },
      h("span", { class: "chev" }, open ? "▾" : "▸"),
      h("span", { class: "grow" }, g.title),
      h("span", { class: "dim" }, `${discs} ${g.kind === "show" ? (discs === 1 ? "file" : "files") : (discs === 1 ? "file" : "discs")}` +
        (open && lengthOf(g) ? ` · ${dur(lengthOf(g))}` : "") + ` · ${gb(g.total_size)}`)),
    open ? titleBody(g) : null);
}

/** When a title spans several rips, label each one in the order it was ripped (ARM stamps the start time). */
function folderRows(g, files, fileRow) {
  if (g.folders.length < 2) return files.map(fileRow);
  const out = [];
  g.folders.forEach((fo, n) => {
    const mine = files.filter((f) => f.folder === fo.name);
    if (!mine.length) return;
    const when = fo.ripped ? new Date(fo.ripped * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })
      : "first rip (no time stamp)";
    out.push(h("div", { class: "rip-head row", title: fo.path },
      h("span", {}, fo.disc_no ? `Disc ${fo.disc_no}` : `Rip ${n + 1}`),
      h("span", { class: "dim grow" }, ` · ${when} · ${fo.name}`),
      h("span", { class: "dim" }, "Disc #"),
      h("input", { type: "number", min: 1, style: "width:56px", value: fo.disc_no || "", placeholder: String(n + 1),
        title: "Type which disc this really is if the order above is wrong; clear it to go back to rip order",
        onchange: (e) => guard(async () => {
          await api("/api/library/disc", { path: fo.path, disc: e.target.value ? Number(e.target.value) : null });
          await loadLibrary(null); renderInbox();
        }) })));
    out.push(...mine.map(fileRow));
  });
  return out.length ? out : files.map(fileRow);
}

const fileLength = (p) => { const s = state.inbox.summaries[p]; return s ? (s.error ? "?" : dur(s.duration)) : "…"; };

function titleBody(g) {
  const ib = state.inbox;
  prefetchSummaries(g.candidates);
  if (ib.extras.has(g.key)) prefetchSummaries(g.folders.flatMap((fo) => fo.files.map((f) => f.path)));
  const sel = new Set(ib.sel[g.key] || []);
  const toggleSel = (p, on) => { on ? sel.add(p) : sel.delete(p); ib.sel[g.key] = [...sel]; };
  const nm = inboxName(g);
  const showAll = ib.extras.has(g.key);
  const all = g.folders.flatMap((fo) => fo.files.map((f) => ({ ...f, folder: fo.name })));
  const main = all.filter(isSource), other = all.filter((f) => !isSource(f));
  const fileRow = (f) => {
    const ob = ib.openFiles.has(f.path);
    const row = h("div", { class: "frow" + (isSource(f) ? "" : " off") },
      h("input", { type: "checkbox", checked: sel.has(f.path), onchange: (e) => toggleSel(f.path, e.target.checked) }),
      h("span", { class: "chev", onclick: () => guard(async () => {
        if (ob) ib.openFiles.delete(f.path); else { ib.openFiles.add(f.path); renderInbox(); await loadSummary(f.path); }
        renderInbox();
      }) }, ob ? "▾" : "▸"),
      h("span", { class: "mono grow", title: f.path }, base(f.path)),
      h("span", { class: "dim" }, f.role + (f.disc_tag ? ` · ${f.disc_tag}` : "")),
      h("span", { class: "dim num", title: "Length" }, fileLength(f.path)),
      h("span", { class: "dim num", title: "Size" }, gb(f.size)));
    return h("div", {}, row, ob ? fileDetails(f) : null);
  };
  return h("div", { class: "tbody" },
    h("div", { class: "row", style: "margin-bottom:8px" },
      h("input", { type: "text", class: "grow", value: nm.title, onchange: (e) => { nm.title = e.target.value.trim(); } }),
      h("input", { type: "text", style: "width:70px", value: nm.year, placeholder: "Year", onchange: (e) => { nm.year = e.target.value.trim(); } }),
      h("button", { class: "small", onclick: () => guard(async () => {
        const r = await lookupName(nm.title, nm.year, { what: g.kind === "show" ? "show" : "movie" });
        if (r) { nm.title = r.title; nm.year = r.year; renderInbox(); }
      }) }, "Look up…"),
      g.kind === "show"
        ? h("button", { class: "primary small", onclick: () => guard(() => sendToTv(g)) }, "Open in TV")
        : h("button", { class: "primary small", onclick: () => guard(() => sendToMovie(g)) }, "Open in Movie editor")),
    ...folderRows(g, main, fileRow),
    other.length ? h("a", { class: "dim link", onclick: () => { showAll ? ib.extras.delete(g.key) : ib.extras.add(g.key); renderInbox(); } },
      (showAll ? "Hide" : "Show") + ` extras and earlier edits (${other.length})`) : null,
    ...(showAll ? other.map(fileRow) : []),
    g.hints.length ? h("details", {}, h("summary", {}, "Notes"), ...g.hints.map((t) => h("p", { class: "dim" }, "• " + t))) : null,
    h("div", { class: "row" },
      h("span", { class: "grow" }),
      h("a", { class: "dim link", onclick: () => guard(async () => { await api("/api/library/classify", { key: g.key, kind: g.kind === "movie" ? "show" : "movie" }); await loadLibrary(null); renderInbox(); }) },
        g.kind === "movie" ? "This is a show" : "This is a movie"),
      h("a", { class: "dim link", onclick: () => guard(async () => { await api("/api/library/classify", { key: g.key, kind: "ignore" }); await loadLibrary(null); renderInbox(); }) }, "Hide from list")));
}

const pendingSummaries = new Set();
/** Read lengths for a title's files in the background, a few at a time, redrawing as they arrive. */
async function prefetchSummaries(paths) {
  const todo = paths.filter((p) => !state.inbox.summaries[p] && !pendingSummaries.has(p));
  todo.forEach((p) => pendingSummaries.add(p));
  let i = 0;
  const worker = async () => {
    while (i < todo.length) {
      const p = todo[i++];
      await loadSummary(p);
      pendingSummaries.delete(p);
      if (currentTab() === "inbox" && !state.inbox.wizard && document.activeElement?.tagName !== "INPUT") renderInbox();
    }
  };
  await Promise.all([worker(), worker(), worker()]);
}

async function loadSummary(path) {
  if (state.inbox.summaries[path]) return;
  try { state.inbox.summaries[path] = await api(`/api/media/summary?${qs({ path })}`); }
  catch (e) { state.inbox.summaries[path] = { error: String(e.message || e) }; }
}

function fileDetails(f) {
  const s = state.inbox.summaries[f.path];
  if (!s) return h("div", { class: "fdet dim" }, "Reading file…");
  if (s.error) return h("div", { class: "fdet bad" }, s.error);
  const kv = (k, v) => h("div", {}, h("span", { class: "dim" }, k + " "), v);
  return h("div", { class: "fdet" },
    kv("Length", dur(s.duration)), kv("Size", gb(s.size)),
    kv("Picture", `${s.resolution} ${s.video}`),
    kv("Audio", s.audio.join("; ") || "none"),
    kv("Subtitles", s.subtitles.length ? `${s.subtitles.length} (${s.subtitle_langs})` : "none"),
    kv("Chapters", String(s.chapters)),
    kv("Folder", f.folder));
}

// ---- wizard: decide movie / show for everything that isn't sorted, then optionally tidy the folders
function renderWizard(root) {
  const ib = state.inbox, w = ib.wizard, d = ib.data;
  const undecided = d.groups.filter((g) => g.kind !== "movie" && g.kind !== "show");
  const close = async () => { ib.wizard = null; ib.preview = null; await loadLibrary(null); renderInbox(); };
  const setKind = (keys, kind) => guard(async () => { await api("/api/library/classify", { keys, kind }); await loadLibrary(null); renderInbox(); });

  if (w.step === 1) {
    const rows = undecided.map((g) => h("div", { class: "frow" },
      h("span", { class: "grow" }, g.title, h("span", { class: "dim" }, `  ${g.file_count} file${g.file_count === 1 ? "" : "s"} · ${gb(g.total_size)} · in ${g.category}`)),
      ...[["movie", "Movie"], ["show", "Show"], ["ignore", "Skip"]].map(([k, label]) =>
        h("button", { class: "small", onclick: () => setKind([g.key], k) }, label))));
    root.replaceChildren(h("div", { class: "panel" },
      h("h2", {}, h("span", { class: "step" }, "1"), "What are these?"),
      h("p", { class: "dim" }, "Mark each title as a movie or a show. Nothing is moved in this step."),
      undecided.length ? h("div", { class: "row", style: "margin-bottom:8px" },
        h("span", { class: "dim" }, "All remaining:"),
        h("button", { class: "small", onclick: () => setKind(undecided.map((g) => g.key), "movie") }, "Movies"),
        h("button", { class: "small", onclick: () => setKind(undecided.map((g) => g.key), "show") }, "Shows")) : null,
      ...(rows.length ? rows : [h("p", {}, "Everything is sorted.")]),
      h("div", { class: "row", style: "margin-top:12px" },
        h("button", { onclick: close }, "Done for now"),
        h("span", { class: "grow" }),
        h("button", { class: "primary", onclick: () => guard(async () => {
          ib.preview = await api("/api/library/organize/preview"); w.step = 2; renderInbox();
        }) }, "Next: tidy the folders →"))));
    return;
  }
  const pv = ib.preview;
  root.replaceChildren(h("div", { class: "panel" },
    h("h2", {}, h("span", { class: "step" }, "2"), "Tidy the folders (optional)"),
    h("p", { class: "dim" }, `Moves sorted titles into Movies/ and Shows/ inside ${d.root}. Nothing is overwritten or deleted, and you can undo it.`),
    pv.moves.length ? h("div", { class: "tlist" }, ...pv.moves.map((m) => h("div", { class: "frow" },
      h("span", { class: "badge" }, m.kind),
      h("span", { class: "mono grow" }, `${m.src.replace(d.root, "…")}  →  ${m.dst.replace(d.root, "…")}`)))) : h("p", {}, "Nothing to move."),
    ...pv.skipped.map((m) => h("p", { class: "bad" }, `Skipped ${m.title}: ${m.reason}`)),
    h("div", { class: "row", style: "margin-top:12px" },
      h("button", { onclick: () => { w.step = 1; renderInbox(); } }, "← Back"),
      h("span", { class: "grow" }),
      h("button", { onclick: close }, "Keep folders as they are"),
      pv.moves.length ? h("button", { class: "primary", onclick: () => guard(async () => {
        const r = await api("/api/library/organize/apply", {});
        ib.lastUndo = r.history_id;
        toast(`Moved ${r.moved}` + (r.failed.length ? `, ${r.failed.length} failed` : ""), !!r.failed.length);
        await close();
      }) }, `Move ${pv.moves.length} item${pv.moves.length === 1 ? "" : "s"}`) : null)));
}

// ================================================================= tabs / boot
function currentTab() { return $("#tabs button.active")?.dataset.tab; }

function showTab(tab) {
  document.querySelectorAll("#tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === tab));
  document.querySelectorAll(".tab").forEach((s) => s.classList.toggle("hidden", s.id !== `tab-${tab}`));
  if (tab === "inbox") guard(async () => { renderInbox(); if (state.settings?.inbox || state.inbox.data?.root) { await loadLibrary(null, { quiet: true }); renderInbox(); } startInboxTimer(); });
  if (tab === "tv") { renderTv(); guard(() => pruneMissingTv()); }
  if (tab === "movie") renderMovie();
  if (tab === "jobs") pollJobs();
  if (tab === "settings") guard(renderSettings);
  renderProjectBar();
  location.hash = tab;
}

window.addEventListener("focus", () => { if (currentTab() === "tv") guard(() => pruneMissingTv()); });
document.querySelectorAll("#tabs button").forEach((b) => b.addEventListener("click", () => showTab(b.dataset.tab)));
window.addEventListener("keydown", (e) => {
  if (e.key === "Escape") $("#modal").classList.add("hidden");
});

async function watchFfmpeg() {
  const st = await api("/api/status").catch(() => null);
  const f = st?.ffmpeg_fetch;
  if (!f || f.state === "idle") return;
  if (f.state === "working") { toast(f.message); setTimeout(watchFfmpeg, 4000); }
  else toast(f.message, f.state !== "done");
}

(async function boot() {
  watchFfmpeg();
  state.settings = await api("/api/settings").catch(() => null);
  showTab((location.hash || "#inbox").slice(1));
  pollJobs();
})();
