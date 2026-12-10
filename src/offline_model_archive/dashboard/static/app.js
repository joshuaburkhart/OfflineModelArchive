"use strict";
/* Offline model archive dashboard. No build step, no dependencies. */

const $ = (s) => document.querySelector(s);
const ICON = { downloading: "↓", verifying: "✓?", done: "✓", paused: "❚❚", queued: "…", planned: "○",
  error: "✕", blocked: "⊘", skipped: "–", "needs-review": "?" };

const params = new URLSearchParams(location.search);
if (params.get("theme")) document.documentElement.dataset.theme = params.get("theme");

function bytes(b) {
  if (b == null) return "–";
  b = +b;
  if (b >= 1e12) return (b / 1e12).toFixed(2) + " TB";
  if (b >= 1e9) return (b / 1e9).toFixed(1) + " GB";
  if (b >= 1e7) return (b / 1e6).toFixed(0) + " MB";
  if (b >= 1e6) return (b / 1e6).toFixed(1) + " MB";
  return (b / 1e3).toFixed(0) + " KB";
}
const rate = (b) => (b > 1 ? bytes(b) + "/s" : "–");
function eta(s) {
  if (!s) return "–";
  s = Math.round(s);
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const cssVar = (name) => getComputedStyle($(".viz-root")).getPropertyValue(name).trim();

/* ---------------- summary + queue ---------------- */
function renderState(st) {
  if (!st) { $("#sub").textContent = "waiting for manager state…"; return; }
  const age = Date.now() / 1000 - (st.updated_epoch || Date.parse(st.updated) / 1000);
  $("#sub").innerHTML = `State updated ${esc(st.updated.replace("T", " "))} · ` +
    (age < 20 ? "manager running" : `<b>manager not responding (${Math.round(age)}s)</b>`) +
    ` · drive free ${bytes(st.free_bytes)}`;
  const pct = (100 * st.done_bytes) / Math.max(st.total_bytes, 1);
  const counts = {};
  st.models.forEach((m) => (counts[m.status] = (counts[m.status] || 0) + 1));
  $("#stats").innerHTML = [
    ["Overall", pct.toFixed(1) + "%"], ["Downloaded", bytes(st.done_bytes) + " / " + bytes(st.total_bytes)],
    ["Speed", rate(st.speed_bps)], ["ETA", eta(st.eta_s)],
    ["Models done", (counts.done || 0) + " / " + st.models.length], ["Active", counts.downloading || 0],
  ].map(([l, v]) => `<div class="stat"><div class="v">${v}</div><div class="l">${l}</div></div>`).join("");
  $("#obar").firstElementChild.style.width = pct + "%";
  $("#obar").setAttribute("aria-valuenow", pct.toFixed(1));
  let b = "";
  if (st.guard) b += `<div class="banner warn">❚❚ Paused by guard: ${esc(st.guard)}</div>`;
  if (st.paused_all) b += `<div class="banner warn">❚❚ All downloads paused (oma resume)</div>`;
  if (age >= 20) b += `<div class="banner crit">✕ Manager has not updated for ${Math.round(age)}s.</div>`;
  $("#banners").innerHTML = b;
  if (st.score_label) $("#scorelabel").textContent = st.score_label;

  const tiers = {};
  st.models.forEach((m) => (tiers[m.tier] ??= { label: m.tier_label, ms: [] }).ms.push(m));
  $("#queue").innerHTML = `<div class="title">Download queue</div><div class="sub">Status · model · minimum hardware · progress · size · speed · ETA</div>` +
    Object.values(tiers).map((t) => {
      const d = t.ms.reduce((a, m) => a + m.done_bytes, 0), T = t.ms.reduce((a, m) => a + m.total_bytes, 0);
      return `<div class="tier"><h3><span>${esc(t.label)}</span><span>${bytes(d)} / ${bytes(T)}</span></h3>` +
        t.ms.map(row).join("") + "</div>";
    }).join("");
}

function row(m) {
  const p = (100 * m.done_bytes) / Math.max(m.total_bytes, 1);
  const n = m.active_files.length;
  const phases = [...new Set(m.active_files.map((f) => f.phase))].join("/");
  const srcs = [...new Set(m.active_files.map((f) => (f.source === "huggingface" ? "HF" : f.source)))].join("+");
  const act = n ? ` · ${n} file${n > 1 ? "s" : ""} ${phases} via ${srcs}` : "";
  const dl = m.status === "downloading";
  return `<div class="row"><span class="badge b-${m.status}"><i>${ICON[m.status] || ""}</i>${m.status}</span>
    <div><div class="name" title="${esc(m.repo)}">${esc(m.name)}</div>
      <div class="meta">${esc(m.min_hw)}${m.score != null ? " · score " + m.score : ""}${act}</div></div>
    <div><div class="bar ${m.status}"><span style="width:${p}%"></span></div>
      <div class="meta">${p.toFixed(1)}% · ${m.files_done}/${m.files_total} files</div></div>
    <div class="num">${bytes(m.done_bytes)} <span class="dim">/ ${bytes(m.total_bytes)}</span></div>
    <div class="num">${dl ? rate(m.speed_bps) : "–"}</div><div class="num">${dl ? eta(m.eta_s) : "–"}</div>
    ${m.error ? `<div class="err">✕ ${esc(m.error)}</div>` : ""}</div>`;
}

/* ---------------- score vs size scatter (SVG) ---------------- */
function renderPerf(perf) {
  if (!perf || !perf.length) { $("#chart").innerHTML = `<div class="sub">No scored models in the config.</div>`; return; }
  const W = 560, H = 360, L = 44, R = 14, T = 12, B = 36;
  const gbs = perf.map((d) => d.gb), sc = perf.map((d) => d.score);
  const x0 = Math.log10(Math.min(...gbs) / 1.6), x1 = Math.log10(Math.max(...gbs) * 1.7);
  const y0 = Math.max(0, Math.min(...sc) - 6), y1 = Math.max(...sc) + 5;
  const X = (g) => L + ((Math.log10(g) - x0) / (x1 - x0)) * (W - L - R);
  const Y = (s) => T + ((y1 - s) / (y1 - y0)) * (H - T - B);
  let s = `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="Scatter of model score against download size">`;
  [1, 3, 10, 30, 100, 300, 1000, 3000].filter((g) => Math.log10(g) > x0 && Math.log10(g) < x1).forEach((g) => {
    s += `<line x1="${X(g)}" x2="${X(g)}" y1="${T}" y2="${H - B}" stroke="var(--border)"/>` +
      `<text x="${X(g)}" y="${H - B + 14}" font-size="10" text-anchor="middle" fill="var(--text-secondary)">${g >= 1000 ? g / 1000 + "k" : g}</text>`;
  });
  const step = y1 - y0 > 30 ? 10 : 5;
  for (let v = Math.ceil(y0 / step) * step; v <= y1; v += step) {
    s += `<line x1="${L}" x2="${W - R}" y1="${Y(v)}" y2="${Y(v)}" stroke="var(--border)"/>` +
      `<text x="${L - 6}" y="${Y(v) + 3}" font-size="10" text-anchor="end" fill="var(--text-secondary)">${v}</text>`;
  }
  [100, 30, 10, 3].forEach((k) => {
    const pts = [];
    for (let i = 0; i <= 60; i++) {
      const g = 10 ** (x0 + ((x1 - x0) * i) / 60), v = (k * g) / 100;
      if (v >= y0 && v <= y1) pts.push(`${X(g).toFixed(1)},${Y(v).toFixed(1)}`);
    }
    if (pts.length > 1) s += `<polyline points="${pts.join(" ")}" fill="none" stroke="var(--muted)" stroke-dasharray="3 3" opacity=".6"/>`;
    const vl = y0 + 2, gl = (100 * vl) / k;
    if (Math.log10(gl) > x0 && Math.log10(gl) < x1) s += `<text x="${X(gl) + 4}" y="${Y(vl)}" font-size="9" fill="var(--text-secondary)">${k}/100 GB</text>`;
  });
  s += `<text x="${(L + W - R) / 2}" y="${H - 4}" font-size="10.5" text-anchor="middle" fill="var(--text-secondary)">Download size (GB, log)</text>`;
  perf.forEach((d, i) => {
    s += `<g class="pt" data-i="${i}"><circle cx="${X(d.gb)}" cy="${Y(d.score)}" r="11" fill="transparent"/>` +
      `<circle cx="${X(d.gb)}" cy="${Y(d.score)}" r="5" fill="${d.archived ? "var(--series-1)" : "var(--muted)"}" stroke="var(--surface-1)" stroke-width="2"/></g>`;
  });
  // Selective direct labels for archived models; greedy placement avoids overlaps with other
  // labels and with points. Labels that cannot be placed are left to the tooltip and table.
  const boxes = perf.map((d) => [X(d.gb) - 6, Y(d.score) - 6, X(d.gb) + 6, Y(d.score) + 6]);
  const hit = (b) => boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1]) ||
    b[0] < L || b[2] > W - R || b[1] < T || b[3] > H - B;
  perf.filter((d) => d.archived).sort((a, b) => b.score - a.score).forEach((d) => {
    const x = X(d.gb), y = Y(d.score), w = d.name.length * 6.1, h = 12;
    const cands = [[x + 8, y + 4, "start"], [x - 8, y + 4, "end"], [x - w / 2, y - 9, "start"], [x - w / 2, y + 17, "start"],
      [x + 6, y - 8, "start"], [x - 6, y - 8, "end"], [x + 6, y + 15, "start"], [x - 6, y + 15, "end"]];
    for (const [tx, ty, anchor] of cands) {
      const x0b = anchor === "end" ? tx - w : tx, b = [x0b - 1, ty - h + 2, x0b + w + 1, ty + 3];
      if (!hit(b)) {
        boxes.push(b);
        s += `<text x="${tx}" y="${ty}" font-size="10" text-anchor="${anchor}" fill="var(--text-primary)">${esc(d.name)}</text>`;
        break;
      }
    }
  });
  $("#chart").innerHTML = s + "</svg>";
  $("#ptable").innerHTML = "<tr><th>Model</th><th>Score</th><th>GB</th><th>pts/100 GB</th><th>Archived</th></tr>" +
    [...perf].sort((a, b) => b.pts_per_100gb - a.pts_per_100gb).map((d) =>
      `<tr><td>${esc(d.name)}</td><td>${d.score}</td><td>${d.gb}</td><td>${d.pts_per_100gb}</td><td>${d.archived ? "yes" : "no"}</td></tr>`).join("");
  const tip = $("#tip");
  document.querySelectorAll(".pt").forEach((g) => {
    g.addEventListener("mousemove", (e) => {
      const d = perf[g.dataset.i];
      tip.innerHTML = `<b>${esc(d.name)}</b><br>Score: ${d.score}<br>Download: ${d.gb} GB<br>${d.pts_per_100gb} pts / 100 GB<br>${d.archived ? "In archive" : "Reference only"}`;
      tip.style.display = "block"; tip.style.left = e.clientX + 14 + "px"; tip.style.top = e.clientY + 14 + "px";
    });
    g.addEventListener("mouseleave", () => (tip.style.display = "none"));
  });
}

/* ---------------- live network chart (canvas, smooth scrolling) ---------------- */
const SERIES = [
  { key: "archive", label: "Archive download", color: "--series-1", fill: true },
  { key: "rx", label: "System receive", color: "--series-3", fill: false },
  { key: "tx", label: "System send", color: "--series-2", fill: false },
];
const net = { samples: [], interval: 1, windowS: 300, ymax: 1e6, hoverX: null, available: true, clockSkew: 0 };

function mergeTelemetry(t) {
  if (!t) return;
  net.interval = t.interval || 1;
  net.available = t.net_available;
  const last = net.samples.length ? net.samples[net.samples.length - 1].t : -Infinity;
  for (const s of t.samples) if (s.t > last) net.samples.push(s);
  if (net.samples.length) net.clockSkew = Date.now() / 1000 - net.samples[net.samples.length - 1].t;
  const keep = 700;
  if (net.samples.length > keep) net.samples.splice(0, net.samples.length - keep);
  renderDisk(t.disk);
  const lastS = net.samples[net.samples.length - 1] || {};
  $("#netlegend").innerHTML = SERIES.map((s) =>
    `<span style="--c:var(${s.color})">${s.label}<b>${lastS[s.key] != null ? rate(lastS[s.key]) : "–"}</b></span>`).join("");
  $("#netnote").textContent = net.available ? "" : "System network counters are unavailable on this OS; showing archive download only.";
}

function niceMax(v) {
  if (v <= 0) return 1e6;
  const p = 10 ** Math.floor(Math.log10(v)), n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
}

function drawNet() {
  const c = $("#netchart"), box = c.parentElement, dpr = window.devicePixelRatio || 1;
  const W = box.clientWidth, H = box.clientHeight;
  if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
  const g = c.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  const L = 58, R = 8, T = 8, B = 20, pw = W - L - R, ph = H - T - B;
  // Render slightly in the past so new samples slide in smoothly from the right edge.
  const now = Date.now() / 1000 - net.clockSkew - net.interval * 1.2;
  const t0 = now - net.windowS;
  const X = (t) => L + ((t - t0) / net.windowS) * pw;
  const vis = net.samples.filter((s) => s.t >= t0 - 2 * net.interval);
  let peak = 0;
  for (const s of vis) for (const se of SERIES) if (s[se.key] != null) peak = Math.max(peak, s[se.key]);
  net.ymax += (niceMax(peak * 1.1) - net.ymax) * 0.08; // ease the scale
  const Y = (v) => T + ph - (v / net.ymax) * ph;

  g.font = "10.5px system-ui, sans-serif"; g.fillStyle = cssVar("--text-secondary"); g.strokeStyle = cssVar("--border"); g.lineWidth = 1;
  const step = niceMax(net.ymax / 4.5);
  for (let v = 0; v <= net.ymax * 1.001; v += step) {
    const y = Math.round(Y(v)) + 0.5;
    g.beginPath(); g.moveTo(L, y); g.lineTo(W - R, y); g.stroke();
    g.textAlign = "right"; g.fillText(v ? rate(v) : "0", L - 6, y + 3);
  }
  g.textAlign = "center";
  const stepS = net.windowS <= 60 ? 15 : net.windowS <= 300 ? 60 : 120;
  for (let a = 0; a <= net.windowS; a += stepS) g.fillText(a === 0 ? "now" : `-${a >= 60 ? a / 60 + "m" : a + "s"}`, L + pw - (a / net.windowS) * pw, H - 5);

  g.save(); g.beginPath(); g.rect(L, T, pw, ph); g.clip();
  for (const se of [...SERIES].reverse()) {
    const col = cssVar(se.color);
    const segs = []; let cur = [];
    for (const s of vis) { if (s[se.key] == null) { if (cur.length) segs.push(cur); cur = []; } else cur.push([X(s.t), Y(s[se.key])]); }
    if (cur.length) segs.push(cur);
    for (const pts of segs) {
      if (pts.length < 2) continue;
      const path = new Path2D();
      path.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < pts.length - 1; i++) { // midpoint quadratic smoothing
        const mx = (pts[i][0] + pts[i + 1][0]) / 2, my = (pts[i][1] + pts[i + 1][1]) / 2;
        path.quadraticCurveTo(pts[i][0], pts[i][1], mx, my);
      }
      path.lineTo(pts[pts.length - 1][0], pts[pts.length - 1][1]);
      if (se.fill) {
        const area = new Path2D(path);
        area.lineTo(pts[pts.length - 1][0], T + ph); area.lineTo(pts[0][0], T + ph); area.closePath();
        g.globalAlpha = 0.14; g.fillStyle = col; g.fill(area); g.globalAlpha = 1;
      }
      g.strokeStyle = col; g.lineWidth = 2; g.lineJoin = "round"; g.stroke(path);
    }
  }
  g.restore();

  const tip = $("#nettip");
  if (net.hoverX != null && net.hoverX >= L && net.hoverX <= W - R && vis.length) {
    const t = t0 + ((net.hoverX - L) / pw) * net.windowS;
    let best = vis[0];
    for (const s of vis) if (Math.abs(s.t - t) < Math.abs(best.t - t)) best = s;
    const x = X(best.t);
    g.strokeStyle = cssVar("--text-secondary"); g.lineWidth = 1; g.setLineDash([3, 3]);
    g.beginPath(); g.moveTo(x, T); g.lineTo(x, T + ph); g.stroke(); g.setLineDash([]);
    for (const se of SERIES) if (best[se.key] != null) {
      g.fillStyle = cssVar(se.color); g.strokeStyle = cssVar("--surface-1"); g.lineWidth = 2;
      g.beginPath(); g.arc(x, Y(best[se.key]), 4, 0, 6.3); g.fill(); g.stroke();
    }
    const ago = Math.max(0, Math.round(now - best.t + net.interval * 1.2));
    tip.innerHTML = `<b>${ago}s ago</b><br>` + SERIES.map((se) => `${se.label}: ${best[se.key] != null ? rate(best[se.key]) : "–"}`).join("<br>");
    tip.style.display = "block";
    tip.style.left = Math.min(x + 12, W - 190) + "px"; tip.style.top = "10px";
  } else tip.style.display = "none";
}
function frame() { drawNet(); requestAnimationFrame(frame); }

function renderDisk(d) {
  if (!d) { $("#disk").innerHTML = `<div class="sub">Drive not available.</div>`; return; }
  const other = Math.max(0, d.used - d.archive_bytes), arch = Math.min(d.archive_bytes, d.used);
  const rem = Math.min(d.remaining_bytes, d.free), after = d.free - d.remaining_bytes;
  const pct = (v) => (100 * v) / Math.max(d.total, 1);
  const rows = [
    ["other", "var(--muted)", "Other data on the drive", other],
    ["arch", "var(--series-1)", "Archive (downloaded)", arch],
    ["rem", "var(--seq-250)", "Still to download", d.remaining_bytes],
    ["free", "var(--track)", "Free after download", Math.max(0, after)],
  ];
  $("#disk").innerHTML =
    `<div class="diskbar" role="img" aria-label="Disk usage"><i class="other" style="width:${pct(other)}%"></i><i class="arch" style="width:${pct(arch)}%"></i><i class="rem" style="width:${pct(rem)}%"></i><i class="free"></i></div>` +
    `<div class="disklist">` + rows.map(([, c, l, v]) => `<span class="sw" style="background:${c}"></span><span>${l}</span><span class="num">${bytes(v)}</span>`).join("") +
    `<span></span><span class="tot">Partition size</span><span class="num tot">${bytes(d.total)}</span></div>` +
    (after < 0 ? `<div class="banner crit">✕ Not enough space: the remaining downloads exceed free space by ${bytes(-after)}.</div>` : "");
}

/* ---------------- polling ---------------- */
async function poll() {
  try { const r = await fetch("state.json"); renderState(r.ok ? await r.json() : null); } catch (e) { renderState(null); }
  try { $("#events").textContent = (await (await fetch("events")).text()).replace(/^(\d{4}-\d\d-\d\d)T/gm, "").replace(/ {2,}/g, "  "); } catch (e) {}
}
async function pollNet() {
  try { mergeTelemetry(await (await fetch("telemetry.json")).json()); } catch (e) {}
}

document.querySelectorAll("#win button").forEach((b) => b.addEventListener("click", () => {
  document.querySelectorAll("#win button").forEach((x) => x.classList.toggle("on", x === b));
  net.windowS = +b.dataset.w;
}));
const canvas = $("#netchart");
canvas.addEventListener("mousemove", (e) => { net.hoverX = e.offsetX; });
canvas.addEventListener("mouseleave", () => { net.hoverX = null; });

const initial = JSON.parse(($("#initial") || { textContent: "{}" }).textContent || "{}");
renderState(initial.state);
renderPerf(initial.perf);
mergeTelemetry(initial.telemetry);
if (initial.events) $("#events").textContent = initial.events.join("\n").replace(/^(\d{4}-\d\d-\d\d)T/gm, "").replace(/ {2,}/g, "  ");
if (initial.telemetry && initial.telemetry.samples.length) { // start at the right scale, no ease-in
  let peak = 0;
  for (const s of initial.telemetry.samples) for (const se of SERIES) if (s[se.key] != null) peak = Math.max(peak, s[se.key]);
  net.ymax = niceMax(peak * 1.1);
}
drawNet(); // first frame synchronously (complete page on first paint)
requestAnimationFrame(frame);
setTimeout(() => $(".viz-root").classList.add("ready"), 50); // enable transitions after first paint
setInterval(poll, 2000);
setInterval(pollNet, 1000);
fetch("perf.json").then((r) => r.json()).then(renderPerf).catch(() => {});
