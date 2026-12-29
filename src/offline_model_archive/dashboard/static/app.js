"use strict";
/* Offline model archive dashboard. No build step, no dependencies. */

const $ = (s) => document.querySelector(s);
const ICON = { replacing: "⇄", "needs-runtime": "⚙", retrying: "↻", downloading: "↓", verifying: "✓?", done: "✓", paused: "❚❚", queued: "…", planned: "○",
  error: "✕", blocked: "⊘", skipped: "–", "needs-review": "?" };

/* ---------------- preferences (persisted in localStorage) ---------------- */
const boot = window.OMA_PREFS || { KEY: "oma.prefs", saved: {}, urlTheme: null };
const DEFAULTS = { theme: "system", units: "bytes", hideDone: false, windowS: 300, smooth: 1, hidden: [], scanFilter: "key", view3d: "3d" };
const prefs = { ...DEFAULTS, ...boot.saved };
if (![60, 300, 600].includes(+prefs.windowS)) prefs.windowS = DEFAULTS.windowS;
prefs.smooth = Math.min(15, Math.max(1, +prefs.smooth || 1));
if (!Array.isArray(prefs.hidden)) prefs.hidden = [];
let theme = boot.urlTheme || prefs.theme;
const urlScan = new URLSearchParams(location.search).get("scan");
if (urlScan === "all" || urlScan === "key") prefs.scanFilter = urlScan; // per-visit override, saved only if changed in the UI

function savePrefs() {
  try { localStorage.setItem(boot.KEY, JSON.stringify(prefs)); } catch (e) { /* storage disabled */ }
}
function applyTheme(value) {
  theme = value;
  if (value === "light" || value === "dark") document.documentElement.dataset.theme = value;
  else delete document.documentElement.dataset.theme;
}

/* ---------------- formatting ---------------- */
function bytes(b) {
  if (b == null) return "–";
  b = +b;
  if (b >= 1e12) return (b / 1e12).toFixed(2) + " TB";
  if (b >= 1e9) return (b / 1e9).toFixed(1) + " GB";
  if (b >= 1e7) return (b / 1e6).toFixed(0) + " MB";
  if (b >= 1e6) return (b / 1e6).toFixed(1) + " MB";
  return (b / 1e3).toFixed(0) + " KB";
}
function rate(b) {
  if (!(b > 1)) return "–";
  if (prefs.units === "bits") {
    const v = b * 8;
    if (v >= 1e9) return (v / 1e9).toFixed(2) + " Gbit/s";
    if (v >= 1e6) return (v / 1e6).toFixed(v >= 1e8 ? 0 : 1) + " Mbit/s";
    return (v / 1e3).toFixed(0) + " kbit/s";
  }
  return bytes(b) + "/s";
}
function eta(s) {
  if (!s) return "–";
  s = Math.round(s);
  const d = Math.floor(s / 86400), h = Math.floor((s % 86400) / 3600), m = Math.floor((s % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
const cssVar = (name) => getComputedStyle($(".viz-root")).getPropertyValue(name).trim();

/* ---------------- summary + queue ---------------- */
let lastState = null;
function renderState(st) {
  lastState = st;
  if (!st) { $("#sub").textContent = "waiting for manager state…"; return; }
  const age = Date.now() / 1000 - (st.updated_epoch || Date.parse(st.updated) / 1000);
  $("#sub").innerHTML = demoMode ? "Simulated activity · No downloads or file changes" : `State updated ${esc(st.updated.replace("T", " "))} · ` +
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
  const hiddenTotal = prefs.hideDone ? counts.done || 0 : 0;
  $("#queue").innerHTML = `<h2 class="title">Download queue${demoMode ? " · Simulated" : ""}</h2><div class="sub">Status · model · minimum hardware · progress · size · speed · ETA` +
    (hiddenTotal ? ` · ${hiddenTotal} completed hidden` : "") + `</div>` +
    Object.values(tiers).map((t) => {
      const d = t.ms.reduce((a, m) => a + m.done_bytes, 0), T = t.ms.reduce((a, m) => a + m.total_bytes, 0);
      const shown = prefs.hideDone ? t.ms.filter((m) => m.status !== "done") : t.ms;
      const hidden = t.ms.length - shown.length;
      return `<div class="tier"><h3><span>${esc(t.label)}</span><span>${bytes(d)} / ${bytes(T)}</span></h3>` +
        shown.map(row).join("") +
        (hidden ? `<div class="hidden-note">✓ ${hidden} completed model${hidden > 1 ? "s" : ""} hidden</div>` : "") + "</div>";
    }).join("");
}

function row(m) {
  const p = (100 * m.done_bytes) / Math.max(m.total_bytes, 1);
  const n = m.active_files.length;
  const phases = [...new Set(m.active_files.map((f) => f.phase))].join("/");
  const srcs = [...new Set(m.active_files.map((f) => (f.source === "huggingface" ? "HF" : f.source)))].join("+");
  const act = n ? ` · ${n} file${n > 1 ? "s" : ""} ${phases} via ${srcs}` : "";
  const dl = m.status === "downloading";
  const pv = m.provenance || {};
  const tip = [`Files: ${m.repo}`, m.upstream ? `Original: ${m.upstream}` : "",
    pv.score ? `Score: ${pv.score.value} (${pv.score.source})` : "",
    pv.size ? `Size: ${bytes(pv.size.bytes)} (${pv.size.source})` : "",
    pv.weights ? `Download sources: ${pv.weights.join(", ")}` : "",
    m.origin === "scan" ? "Added automatically by the new-model scan" : ""].filter(Boolean).join("\n");
  const origin = m.origin === "scan" ? ` · <span class="origin">added by scan</span>` : "";
  const runtime = m.kind === "runtime"
    ? ` · needed by ${(m.needed_by || []).length} model${(m.needed_by || []).length === 1 ? "" : "s"}`
    : (m.requires || []).length ? ` · runs on ${esc(m.requires.join(", "))}${m.arch ? " (" + esc(m.arch) + ")" : ""}` : "";
  return `<div class="row"><span class="badge b-${m.status}"><i aria-hidden="true">${ICON[m.status] || ""}</i>${m.status}</span>
    <div><div class="name" title="${esc(tip)}">${esc(m.name)}</div>
      <div class="meta">${esc(m.min_hw)}${m.score != null ? " · score " + m.score : ""}${origin}${runtime}${act}</div></div>
    <div><div class="bar ${m.status}"><span style="width:${p}%"></span></div>
      <div class="meta">${p.toFixed(1)}% · ${m.files_done}/${m.files_total} files</div></div>
    <div class="num">${bytes(m.done_bytes)} <span class="dim">/ ${bytes(m.total_bytes)}</span></div>
    <div class="num">${dl ? rate(m.speed_bps) : "–"}</div><div class="num">${dl ? eta(m.eta_s) : "–"}</div>
    ${m.error ? `<div class="err${m.status === "retrying" || m.status === "replacing" ? " soft" : ""}">${m.status === "retrying" ? "↻" : m.status === "replacing" ? "⇄" : "✕"} ${esc(m.error)}</div>` : ""}</div>`;
}

/* ---------------- 3D frontier + replacements ---------------- */
let lastFrontier = null, selected = null;
const gbText = (v) => (v >= 1000 ? (v / 1000).toFixed(2) + " TB" : v.toFixed(1) + " GB");
function renderFrontier(d) {
  lastFrontier = d;
  if (!d) return;
  if (d.metric_label) $("#scorelabel").textContent = d.metric_label;
  Frontier3D.setData(d);
  $("#f-unscored").textContent = d.unscored && d.unscored.length ? `not shown (no score yet): ${d.unscored.length} models` : "";
  const status = (p) => (p.kind === "candidate" ? "candidate" : p.kind === "reference" ? "reference" : p.on_shell ? "on the surface" : "inside the shell");
  const link = (name, url) => url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(name)}</a>` : esc(name);
  $("#ptable").innerHTML = `<tr><th>Model</th><th>Score</th><th>Storage</th><th>VRAM (est.)</th><th>Where</th></tr>` +
    [...d.points].sort((a, b) => b.score - a.score).map((p) =>
      `<tr data-item-id="${esc(p.id)}"><td>${link(p.name, p.source_url)}</td><td>${p.score}</td><td>${gbText(p.storage_gb)}</td><td>${gbText(p.vram_gb)}</td><td>${status(p)}</td></tr>`).join("");
  renderHardware(d.hardware);
  renderReplacements(d);
}

let selectedPairIdx = null, showAllPairs = false;
let pairSortCol = "hw_host_eff_index", pairSortDir = -1;
let hwCtxK = 8, hwKwhRate = 0.40, hwWeightMode = "anderson";
function renderHardware(hw) {
  const wrap = $("#hw-pairs-wrap"), tbl = $("#hw-pairs-table"), hwTbl = $("#hwtable");
  if (!hw || !hw.systems || !hw.systems.length) {
    if (wrap) wrap.style.display = "none";
    if (hwTbl) hwTbl.innerHTML = "";
    return;
  }
  if (wrap) wrap.style.display = "";
  const link = (name, url) => url ? `<a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(name)}</a>` : esc(name);
  const PAIR_COLS = [
    ["hw_host_eff_index", "Host Eff", "Host Efficiency Index: Hosted Performance Index divided by (Monthly 3-yr TCO / $100). Measures hosted LLM performance points delivered per $100/month of amortized hardware + electricity cost."],
    ["llm_name", "LLM", "Archived open-weight language model and its AA Intelligence Index v5 benchmark score. Click the link to open the canonical Hugging Face model page."],
    ["llm_ai_perf_index", "AI Perf", "AI Performance Index (50 + 15z): pure LLM capability combining Intelligence, Context/KV efficiency, and Active-parameter (MoE) efficiency (excludes hardware cost)."],
    ["hw_name", "Compute Hardware", "Authoritative NEW pre-built PC, workstation, or all-in-one computer. Click the link to open the canonical vendor or retailer page."],
    ["hw_pure_compute_perf", "Compute Perf", "Computational Performance Index (50 + 15z): pure hardware speed combining 65% log10 memory bandwidth (decode) + 35% log10 FP16/BF16 TFLOPS (prefill), excluding power and price."],
    ["hw_price_usd", "Price", "Upfront retail purchase price (USD) of the NEW pre-built compute system before electricity or amortization."],
    ["llm_required_vram_gb", "VRAM (req/usable)", "Required LLM runtime VRAM (weights + 10% overhead + 1 GB + KV cache at selected context) vs. usable hardware VRAM after OS/driver reserve, plus remaining headroom."],
    ["est_tok_s", "Decode", "Estimated token generation speed (tok/s): effective hardware memory bandwidth divided by active parameter bytes plus KV-cache read bytes per token."],
    ["est_ttft_s", "TTFT", "Estimated Time-to-First-Token (seconds) for prompt prefill, derived from hardware FP16/BF16 TFLOPS at 45% MFU and the model's active parameters."],
    ["tco_monthly_usd", "3yr TCO", "3-year monthly Total Cost of Ownership: Price / 36 months plus monthly electricity (4 h/day active TDP + 20 h/day idle) at your selected $/kWh rate."],
    ["breakeven_months", "Break-even", "Estimated months for upfront hardware cost to break even against a mid-tier cloud API ($3.00/1M tokens at 50M tok/mo) net of monthly electricity."],
  ];
  const cmpPair = (a, b) => {
    const va = a[pairSortCol], vb = b[pairSortCol];
    if (va == null && vb == null) return 0;
    if (va == null) return 1;
    if (vb == null) return -1;
    if (typeof va === "string" || typeof vb === "string") return pairSortDir * String(va).localeCompare(String(vb));
    return pairSortDir * (Number(va) - Number(vb));
  };
  const pairs = (hw.pairs || [])
    .filter((p) => p.fits !== false && (p.hw_usable_vram_gb == null || p.llm_required_vram_gb == null || p.hw_usable_vram_gb >= p.llm_required_vram_gb))
    .sort((a, b) => cmpPair(a, b) || (b.hw_host_eff_index ?? -1) - (a.hw_host_eff_index ?? -1));
  hw._sortedPairs = pairs;
  const visiblePairs = showAllPairs ? pairs : pairs.slice(0, 10);
  const ties = pairs.filter((p) => p.near_tie).length;
  const ctxLabel = hw.context_k ? `${hw.context_k}k ctx` : `${hwCtxK}k ctx`;
  const kwhLabel = hw.kwh_rate != null ? `$${Number(hw.kwh_rate).toFixed(2)}/kWh` : `$${hwKwhRate.toFixed(2)}/kWh`;
  const toggleBtn = pairs.length > 10
    ? ` <button type="button" class="btn" id="toggle-all-pairs" style="margin-left:8px;padding:2px 8px;font-size:11.5px">${showAllPairs ? "Show top 10 ▴" : `Show all ${pairs.length} viable pairs ▾`}</button>`
    : "";
  $("#hw-pairs-sub").innerHTML = pairs.length
    ? `Viable fitting LLM ↔ Compute Hardware pairs (${ctxLabel}, ${kwhLabel} · click any header to sort · ${pairs.length} total viable, ${ties} near-tie${ties === 1 ? "" : "s"})${toggleBtn}`
    : `No hardware system fits the currently scored models at ${ctxLabel}.`;
  const tbtn = $("#toggle-all-pairs");
  if (tbtn) tbtn.addEventListener("click", () => { showAllPairs = !showAllPairs; renderHardware(hw); });
  const hdrs = PAIR_COLS.map(([k, lbl, ttl]) => {
    const arrow = pairSortCol === k ? (pairSortDir < 0 ? " ▼" : " ▲") : "";
    return `<th data-sort="${k}" style="cursor:pointer;user-select:none"${ttl ? ` title="${esc(ttl)}"` : ""}>${esc(lbl)}${arrow}</th>`;
  }).join("");
  tbl.innerHTML = `<tr><th title="Row rank in the current sort order (near-tie badge marks pairs within 15% of the closest 3D shell distance).">#</th>${hdrs}</tr>` +
    visiblePairs.map((p, i) => `<tr class="hw-pair-row${selectedPairIdx === i ? " active" : ""}" data-pi="${i}" style="cursor:pointer">` +
      `<td>${i + 1}${p.near_tie ? ' <span class="badge b-done">near-tie</span>' : ""}</td>` +
      `<td><b>${p.hw_host_eff_index ?? "—"}</b></td>` +
      `<td>${link(p.llm_name, p.llm_source_url)} (${p.llm_score})</td>` +
      `<td><b>${p.llm_ai_perf_index ?? "—"}</b></td>` +
      `<td>${link(p.hw_name, p.hw_source_url)}</td>` +
      `<td><b>${p.hw_pure_compute_perf ?? "—"}</b></td>` +
      `<td>$${Math.round(p.hw_price_usd).toLocaleString("en-US")}</td>` +
      `<td>${p.llm_required_vram_gb ?? p.llm_vram_gb}/${p.hw_usable_vram_gb ?? p.hw_vram_gb} GB (+${p.vram_headroom_gb})</td>` +
      `<td>~${p.est_tok_s} tok/s</td>` +
      `<td>${p.est_ttft_s != null ? p.est_ttft_s.toFixed(2) + "s" : "—"}</td>` +
      `<td>${p.tco_monthly_usd != null ? "$" + Math.round(p.tco_monthly_usd) + "/mo" : "—"}</td>` +
      `<td>${p.breakeven_months != null ? p.breakeven_months.toFixed(1) + " mo" : "—"}</td></tr>`).join("");
  hwTbl.innerHTML = `<tr>` +
    `<th title="Authoritative NEW pre-built PC or workstation model name; click to open vendor/retailer page.">System</th>` +
    `<th title="Manufacturer or major US retailer selling this NEW system.">Vendor</th>` +
    `<th title="Upfront retail purchase price in USD.">Price</th>` +
    `<th title="Usable VRAM/unified memory after OS/driver reserve out of total nominal VRAM (U = unified memory).">VRAM (usable)</th>` +
    `<th title="Best-fit archived LLM m*(h) maximizing intelligence subject to strict VRAM fit and >=10 tok/s usability floor.">Best-Fit Model m*(h)</th>` +
    `<th title="AA Intelligence Index v5 benchmark score of the best-fit hosted model m*(h).">Hosted Intel</th>` +
    `<th title="Estimated decode speed (tok/s) and prefill Time-to-First-Token (s) when running m*(h) on this hardware.">Hosted tok/s · TTFT</th>` +
    `<th title="Hosted Performance Index (0–100): 65% Hosted Intelligence + 35% log10(Hosted tok/s).">Hosted Idx</th>` +
    `<th title="3-year monthly Total Cost of Ownership: Price/36 + monthly electricity at your selected $/kWh.">3yr TCO</th>` +
    `<th title="Months to break even vs. the cloud API tier matching m*(h)'s intelligence (budget $0.60, mid $3.00, frontier $10.00 / 1M tokens).">Tier Break-Even</th></tr>` +
    [...hw.systems].sort((a, b) => (b.hosted_perf_index ?? -1) - (a.hosted_perf_index ?? -1) || a.price_usd - b.price_usd).map((s) =>
      `<tr data-item-id="${esc(s.id)}"><td>${link(s.name, s.source_url || s.url)}</td><td>${esc(s.vendor)}</td><td>$${Math.round(s.price_usd).toLocaleString("en-US")}</td>` +
      `<td>${s.usable_vram_gb ?? s.vram_gb}/${s.vram_gb} GB${s.unified_memory ? " (U)" : ""}</td>` +
      `<td>${s.best_model_name ? link(s.best_model_name, s.best_model_url) + (s.hosted_below_floor ? ' <span class="badge b-deferred">&lt;10 tok/s</span>' : "") : "—"}</td>` +
      `<td>${s.hosted_intel ?? "—"}</td>` +
      `<td>${s.hosted_tok_s != null ? `~${s.hosted_tok_s} tok/s · ${s.hosted_ttft_s != null ? s.hosted_ttft_s.toFixed(2) + "s" : "—"}` : "—"}</td>` +
      `<td><b>${s.hosted_perf_index ?? "—"}</b></td>` +
      `<td>${s.tco_monthly_usd != null ? "$" + Math.round(s.tco_monthly_usd) + "/mo" : "—"}</td>` +
      `<td>${s.hosted_api_tier ? `${esc(s.hosted_api_tier)}: ${s.hosted_breakeven_months != null ? s.hosted_breakeven_months.toFixed(1) + " mo" : "n/a"}` : "—"}</td></tr>`).join("");
  renderIndicesCard(hw.index_breakdown);
  renderPca(hw.pca);
}

function valColor(t) {
  // Continuous 3-stop perceptual gradient: indigo (#3b4cc0) -> teal (#14b8a6) -> gold (#f59e0b)
  const u = Math.max(0, Math.min(1, t));
  const c0 = u < 0.5 ? [59, 76, 192] : [20, 184, 166];
  const c1 = u < 0.5 ? [20, 184, 166] : [245, 158, 11];
  const f = u < 0.5 ? u * 2 : (u - 0.5) * 2;
  const rgb = c0.map((a, i) => Math.round(a + (c1[i] - a) * f));
  return `rgb(${rgb[0]},${rgb[1]},${rgb[2]})`;
}

const pcaViews = {};
function drawPca3D(canvas, pca, kind, st) {
  if (!canvas || !pca || !pca.points || !pca.points.length) return;
  const dpr = window.devicePixelRatio || 1, W = canvas.clientWidth || 520, H = canvas.clientHeight || 400;
  if (canvas.width !== Math.round(W * dpr) || canvas.height !== Math.round(H * dpr)) {
    canvas.width = Math.round(W * dpr); canvas.height = Math.round(H * dpr);
  }
  const g = canvas.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  const css = (n) => getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(n).trim();
  const ink = css("--text-secondary"), border = css("--border"), fg = css("--text-primary"), surf = css("--surface-1");

  const pts = pca.points;
  const maxR = Math.max(0.8, ...pts.map((p) => Math.hypot(p.pc1, p.pc2, p.pc3 || 0))) * 1.05;
  const cy = Math.cos(st.yaw), sy = Math.sin(st.yaw), cp = Math.cos(st.pitch), sp = Math.sin(st.pitch);
  const scale = Math.min(W, H) * 0.46, D = 3.8;
  const proj = (x, y, z) => {
    const nx = x / maxR, ny = y / maxR, nz = z / maxR;
    const x1 = nx * cy - ny * sy, y1 = nx * sy + ny * cy;
    const up = nz * cp - y1 * sp, depth = nz * sp + y1 * cp;
    const f = D / (D + depth);
    return [W / 2 + x1 * f * scale, H / 2 - up * f * scale, depth];
  };
  const line = (a, b, col, w, dash) => {
    g.strokeStyle = col; g.lineWidth = w || 1; g.setLineDash(dash || []);
    g.beginPath(); g.moveTo(a[0], a[1]); g.lineTo(b[0], b[1]); g.stroke(); g.setLineDash([]);
  };

  // 3D PC1 / PC2 / PC3 axes
  const ve = pca.var_explained || [0, 0, 0];
  const orig = proj(0, 0, 0);
  const axDefs = [
    [[maxR, 0, 0], [-maxR, 0, 0], `PC1 (${ve[0] || 0}%)`],
    [[0, maxR, 0], [0, -maxR, 0], `PC2 (${ve[1] || 0}%)`],
    [[0, 0, maxR], [0, 0, -maxR], `PC3 (${ve[2] || 0}%)`],
  ];
  g.font = "600 10.5px system-ui, sans-serif";
  for (const [pos, neg, lbl] of axDefs) {
    const p1 = proj(...pos), p0 = proj(...neg);
    line(p0, p1, border, 1, [3, 3]);
    g.fillStyle = ink; g.textAlign = "center"; g.fillText(lbl, p1[0], p1[1] - 6);
  }

  // Biplot feature-loading vectors in 3D
  const arrowScale = maxR * 0.72;
  g.font = "500 10px system-ui, sans-serif";
  for (const l of pca.loadings || []) {
    const tip = proj((l.pc1 || 0) * arrowScale, (l.pc2 || 0) * arrowScale, (l.pc3 || 0) * arrowScale);
    const lblP = proj((l.pc1 || 0) * arrowScale * 1.15, (l.pc2 || 0) * arrowScale * 1.15, (l.pc3 || 0) * arrowScale * 1.15);
    g.globalAlpha = 0.55;
    line(orig, tip, ink, 1.3);
    g.fillStyle = ink; g.textAlign = "center"; g.fillText(l.feature, lblP[0], lblP[1]);
    g.globalAlpha = 1;
  }

  // Project and depth-sort points
  const vr = pca.value_range || [0, 100], span = Math.max(vr[1] - vr[0], 0.01);
  const screen = pts.map((p) => ({ p, s: proj(p.pc1, p.pc2, p.pc3 || 0), col: valColor(((p.value ?? 50) - vr[0]) / span) }))
    .sort((a, b) => b.s[2] - a.s[2]);
  st.screen = screen;
  for (const item of screen) {
    const { p, s, col } = item;
    const isHov = st.hover && st.hover.p.id === p.id;
    const r = (p.on_shell ? 6.5 : 4.8) + (isHov ? 2.2 : 0);
    g.beginPath(); g.arc(s[0], s[1], r, 0, Math.PI * 2);
    g.fillStyle = col; g.globalAlpha = p.on_shell || isHov ? 0.96 : 0.72; g.fill();
    g.globalAlpha = 1;
    g.lineWidth = isHov ? 2.6 : p.on_shell ? 1.8 : 1;
    g.strokeStyle = isHov ? css("--series-2") : p.on_shell ? fg : surf;
    g.stroke();
  }

  // Lollipop callout labels (short leader line + concise label) with 2D screen-space collision avoidance
  const boxes = [];
  const fitsBox = (x, y, w) => {
    const b = [x, y - 10, x + w, y + 3];
    if (b[0] < 4 || b[2] > W - 4 || b[1] < 4 || b[3] > H - 4) return false;
    if (boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1])) return false;
    boxes.push(b);
    return true;
  };
  const labelOrder = [...screen].sort((a, b) => {
    const ah = st.hover && st.hover.p.id === a.p.id ? 2 : a.p.on_shell ? 1 : 0;
    const bh = st.hover && st.hover.p.id === b.p.id ? 2 : b.p.on_shell ? 1 : 0;
    return bh - ah || a.s[2] - b.s[2];
  });
  g.font = "500 9.5px system-ui, sans-serif";
  for (const { p, s, col } of labelOrder) {
    const isHov = st.hover && st.hover.p.id === p.id;
    const shortName = p.name.length > 22 ? p.name.slice(0, 21) + "…" : p.name;
    const dx = s[0] - W / 2, dy = s[1] - H / 2;
    const len = Math.hypot(dx, dy) || 1;
    const lx = s[0] + (dx / len) * 15, ly = s[1] + (dy / len) * 15;
    const tw = shortName.length * 5.4 + 4;
    const rightSide = dx >= 0;
    const tx = rightSide ? lx + 3 : lx - 3 - tw;
    if (!fitsBox(tx, ly, tw)) continue;
    g.globalAlpha = isHov ? 1 : 0.78;
    line([s[0], s[1]], [lx, ly], col, isHov ? 1.5 : 1);
    g.fillStyle = isHov ? fg : ink;
    g.textAlign = rightSide ? "left" : "right";
    g.fillText(shortName, rightSide ? lx + 4 : lx - 4, ly + 3);
    g.globalAlpha = 1;
  }
}

function mountPca3D(canvas, pca, kind) {
  const st = pcaViews[kind] || (pcaViews[kind] = { yaw: -0.58, pitch: 0.34, drag: null, hover: null, screen: [] });
  st.pca = pca; st.canvas = canvas;
  drawPca3D(canvas, pca, kind, st);
  if (canvas.dataset.bound) return;
  canvas.dataset.bound = "1";
  const tip = $("#pcatip");
  canvas.addEventListener("pointerdown", (e) => { st.drag = [e.clientX, e.clientY, st.yaw, st.pitch]; canvas.setPointerCapture(e.pointerId); });
  canvas.addEventListener("pointermove", (e) => {
    if (st.drag) {
      st.yaw = st.drag[2] + (e.clientX - st.drag[0]) * 0.008;
      st.pitch = Math.max(-1.4, Math.min(1.4, st.drag[3] + (e.clientY - st.drag[1]) * 0.008));
      st.hover = null; if (tip) tip.style.display = "none";
      drawPca3D(canvas, st.pca, kind, st); return;
    }
    const rect = canvas.getBoundingClientRect(), x = e.clientX - rect.left, y = e.clientY - rect.top;
    let best = null, bd = 14;
    for (const item of st.screen || []) { const dd = Math.hypot(item.s[0] - x, item.s[1] - y); if (dd < bd) { bd = dd; best = item; } }
    if (best !== st.hover) {
      st.hover = best;
      highlightRugTicks(best ? best.p.id : null);
      drawPca3D(canvas, st.pca, kind, st);
    }
    if (best && tip) {
      const p = best.p, label = (st.pca && st.pca.value_label) || "Value";
      tip.innerHTML = kind === "hw"
        ? `<b>${esc(p.name)}</b>${p.vendor ? ` (${esc(p.vendor)})` : ""}<br>${esc(label)}: <b>${p.value}</b> · Usable VRAM: ${p.vram_gb ?? "—"} GB<br>` +
          (p.best_model_name ? `Best-fit: ${esc(p.best_model_name)} (~${p.tok_s ?? "—"} tok/s)<br>` : "") +
          `3-yr TCO: ${p.tco_monthly_usd != null ? "$" + Math.round(p.tco_monthly_usd) + "/mo" : "—"} · PC=(${p.pc1}, ${p.pc2}, ${p.pc3 ?? 0})`
        : `<b>${esc(p.name)}</b><br>${esc(label)}: <b>${p.value}</b> · Score: ${p.score ?? "—"}<br>` +
          `Req VRAM: ${p.vram_gb ?? "—"} GB · PC=(${p.pc1}, ${p.pc2}, ${p.pc3 ?? 0})`;
      tip.style.display = "block";
      tip.style.left = Math.min(e.clientX + 14, window.innerWidth - 280) + "px";
      tip.style.top = Math.max(8, e.clientY - 12) + "px";
    } else if (tip) tip.style.display = "none";
  });
  const end = () => { st.drag = null; };
  canvas.addEventListener("pointerup", end); canvas.addEventListener("pointercancel", end);
  canvas.addEventListener("pointerleave", () => { st.hover = null; if (tip) tip.style.display = "none"; highlightRugTicks(null); drawPca3D(canvas, st.pca, kind, st); });
}

function renderPcaCard(title, pca, gradId, cid) {
  if (!pca || !pca.points || !pca.points.length) return "";
  const vr = pca.value_range || [0, 100];
  return `<div><div style="display:flex;justify-content:space-between;align-items:center;margin-bottom:6px;gap:8px;flex-wrap:wrap">` +
    `<span style="font-weight:600;font-size:13.5px">${esc(title)}</span>` +
    `<span style="display:inline-flex;align-items:center;gap:6px;font-size:11px;color:var(--text-secondary)">` +
    `${esc(pca.value_label || "Value")}: ${vr[0]}` +
    `<svg width="78" height="10" viewBox="0 0 78 10"><defs><linearGradient id="${gradId}" x1="0" x2="1"><stop offset="0%" stop-color="#3b4cc0"/><stop offset="50%" stop-color="#14b8a6"/><stop offset="100%" stop-color="#f59e0b"/></linearGradient></defs><rect width="78" height="10" rx="3" fill="url(#${gradId})"/></svg>` +
    `${vr[1]}</span></div>` +
    `<canvas id="${cid}" style="width:100%;height:400px;display:block;border:1px solid var(--border);border-radius:10px;background:var(--surface-1);cursor:grab;touch-action:none"></canvas></div>`;
}

function renderPca(pca) {
  const el = $("#pca-grid");
  if (!el || !pca) return;
  if (!$("#pca-llm-c")) {
    el.innerHTML = renderPcaCard("LLMs (3D PCA · drag to rotate)", pca.llm, "pca-grad-llm", "pca-llm-c") +
      renderPcaCard("Compute Hardware (3D PCA · drag to rotate)", pca.hw, "pca-grad-hw", "pca-hw-c");
  }
  mountPca3D($("#pca-llm-c"), pca.llm, "llm");
  mountPca3D($("#pca-hw-c"), pca.hw, "hw");
}

function bindPcaTooltips() {}

function renderRugStrip(strip, color) {
  const W = 220, H = 22;
  const ticks = (strip.ticks || []).map((t) => {
    const x = (6 + (t.norm / 100) * (W - 12)).toFixed(1);
    return `<line class="rug-tick" data-item-id="${esc(t.id)}" x1="${x}" y1="3" x2="${x}" y2="${H - 3}" stroke="${color}" stroke-width="1.5" opacity="0.55"><title>${esc(t.name)}: ${t.raw} ${esc(strip.unit)} (${t.norm}/100)</title></line>`;
  }).join("");
  return `<div style="display:flex;align-items:center;gap:10px;margin:4px 0;font-size:12px">` +
    `<span style="min-width:150px">${esc(strip.label)}</span>` +
    `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" style="overflow:visible;flex-shrink:0">` +
    `<line x1="6" y1="${H / 2}" x2="${W - 6}" y2="${H / 2}" stroke="var(--border)" stroke-width="1.5"/>${ticks}</svg>` +
    `<span class="sub" style="font-size:11px">min ${strip.min} · med ${strip.median} · max ${strip.max} ${esc(strip.unit)}</span></div>`;
}

function renderCorrTable(labels, mat) {
  if (!labels || !mat || !mat.length) return "";
  const hdr = `<tr><th></th>${labels.map((l) => `<th>${esc(l)}</th>`).join("")}</tr>`;
  const rows = mat.map((r, i) => `<tr><th>${esc(labels[i])}</th>${r.map((v) => `<td class="n">${v.toFixed(2)}</td>`).join("")}</tr>`).join("");
  return `<table class="t" style="max-width:300px;font-size:11px;margin:6px 0">${hdr}${rows}</table>`;
}

const EQUATIONS_HTML = `<div class="eq-grid">
  <div class="eq-box"><div class="eq-title">1. Z-Score Standardization &amp; Scaling</div>
    <div class="math"><var>z</var><sub><var>ij</var></sub> = (<var>x</var><sub><var>ij</var></sub> − μ<sub><var>j</var></sub>) / σ<sub><var>j</var></sub></div>
    <div class="math">Index<sub><var>i</var></sub> = clip(50 + 15 · Σ<sub><var>j</var></sub> <var>w</var><sub><var>j</var></sub> <var>z</var><sub><var>ij</var></sub>, 0, 100)</div>
    <div class="sub" style="font-size:11px">Skewed physical inputs (BW, TFLOPS, GB/s/W, active-param eff, tok/s) are log-transformed before z-scoring.</div></div>
  <div class="eq-box"><div class="eq-title">2. Anderson (2008) Inverse-Covariance Weights</div>
    <div class="math"><b>w</b> = (Σ + 0.05·<b>I</b>)<sup>−1</sup><b>1</b> / (<b>1</b><sup>T</sup>(Σ + 0.05·<b>I</b>)<sup>−1</sup><b>1</b>)</div>
    <div class="sub" style="font-size:11px">Downweights redundant correlated components; toggle <b>Manual</b> for fixed domain weights (LLM 60/20/20, HW 50/25/25).</div></div>
  <div class="eq-box"><div class="eq-title">3. Strict VRAM Fit Gate &amp; Hosted Performance Index</div>
    <div class="math">usable_vram(<var>h</var>) ≥ required_vram(<var>m</var>, <var>L</var>)</div>
    <div class="math">HostIdx(<var>m</var>, <var>h</var>) = 0.65·<var>I</var><sub>norm</sub>(<var>m</var>) + 0.35·<var>S</var><sub>norm</sub>(log<sub>10</sub>(tok/s(<var>m</var>, <var>h</var>)))</div>
    <div class="sub" style="font-size:11px">where tok/s = BW<sub>eff</sub> / (ActiveBytes + KVBytes) at context <var>L</var> ∈ {8k, 32k, 128k}.</div></div>
  <div class="eq-box"><div class="eq-title">4. 3-Year Monthly TCO &amp; Host Efficiency Index</div>
    <div class="math">TCO<sub>mo</sub>(<var>h</var>) = Price(<var>h</var>)/36 + Power<sub>mo</sub>(<var>h</var>, $/kWh)</div>
    <div class="math">HostEff(<var>m</var>, <var>h</var>) = HostIdx(<var>m</var>, <var>h</var>) / (TCO<sub>mo</sub>(<var>h</var>) / 100)</div>
    <div class="sub" style="font-size:11px">Hosted Performance Index points per $100/mo of 3-yr TCO (4 h/day active + 20 h/day idle).</div></div>
</div>`;

function renderIndicesCard(bd) {
  const el = $("#indices-body");
  if (!el || !bd) return;
  const alphaBadge = (a) => a != null ? `<span class="badge b-done">Cronbach's α = ${a.toFixed(3)}</span>` : `<span class="badge b-deferred">α: n/a</span>`;
  el.innerHTML = EQUATIONS_HTML +
    `<div style="margin-bottom:14px"><div class="sub" style="margin-bottom:4px"><b>${esc(bd.llm_formula)}</b> ${alphaBadge(bd.llm_cronbach_alpha)}</div>` +
    (bd.llm_strips || []).map((s) => renderRugStrip(s, "var(--series-1)")).join("") +
    renderCorrTable(bd.llm_corr_labels, bd.llm_corr) + `</div>` +
    `<div><div class="sub" style="margin-bottom:4px"><b>${esc(bd.hw_formula)}</b> ${alphaBadge(bd.hw_cronbach_alpha)}</div>` +
    (bd.hw_strips || []).map((s) => renderRugStrip(s, "var(--good)")).join("") +
    renderCorrTable(bd.hw_corr_labels, bd.hw_corr) + `</div>`;
}

function highlightRugTicks(itemId) {
  for (const el of document.querySelectorAll(".rug-tick")) {
    const match = itemId && el.dataset.itemId === itemId;
    el.setAttribute("stroke-width", match ? "3.5" : "1.5");
    el.setAttribute("opacity", itemId ? (match ? "1" : "0.22") : "0.55");
  }
}

function renderReplacements(d) {
  const props = d.proposals || [];
  const open = props.filter((p) => p.status === "proposed");
  const frees = open.reduce((t, p) => t + p.frees_gb, 0);
  const limit = d.storage_limit_gb;
  $("#repl-sub").textContent = (props.length ? `${open.length} proposed${open.length ? ` · approving all would free about ${gbText(Math.max(0, frees))}` : ""}` : "No models sit inside the frontier.") +
    ` · archive ${gbText(d.archive_gb)}` + (limit ? ` of a ${gbText(limit)} limit` : " (no storage limit set)");
  $("#repl-list").innerHTML = props.map((p, i) => `
    <div class="repl${selected === p.id ? " active" : ""}" data-i="${i}" tabindex="0">
      <div><span class="badge b-${p.status}">${esc(proposalStatus(p.status))}</span>
        <p style="margin-top:6px">${esc(p.explanation)}</p>
        <div class="chips"><span>estimated space saved ${gbText(p.frees_gb)}</span>${p.download_gb ? `<span>download size ${gbText(p.download_gb)}</span>` : "<span>replacement already archived</span>"}
          <span>VRAM ${p.remove.vram_gb} → ${p.keep.vram_gb} GB</span><span>score ${p.remove.score} → ${p.keep.score}</span></div>${p.status === "proposed" && p.download_gb && p.fit ? `<p class="${p.fit.ok ? "sub" : "nofit"}" style="margin-top:6px">${esc(p.fit.reason)}${p.fit.ok ? "" : " Change the storage allocation to approve this."}</p>` : ""}</div>
      <div class="actions">${p.status === "proposed" ? `<button type="button" class="btn primary" data-act="approve" data-i="${i}"${p.fit && !p.fit.ok ? " disabled" : ""}>${demoMode ? "Simulate approval" : "Approve"}</button><button type="button" class="btn" data-act="reject" data-i="${i}">${demoMode ? "Simulate rejection" : "Reject"}</button>` : ""}
        <button type="button" class="btn" data-act="show" data-i="${i}" aria-pressed="${selected === p.id}">${selected === p.id ? "Hide" : "Show"} in 3D</button></div>
    </div>`).join("");
}

function proposalStatus(status) {
  if (demoMode) return "Demo · " + status;
  const labels = {
    approved: "Approved · awaiting verification check",
    "downloading-replacement": "Approved · transfer requested",
    done: "Replacement verified · previous model retired",
  };
  return labels[status] || status.replace(/-/g, " ");
}

async function decide(p, action) {
  if (action === "approve") {
    $("#confirm-text").textContent = p.explanation;
    $("#confirm-note").textContent = demoMode
      ? "Only the demo status changes. All tabs share it until the server restarts."
      : p.download_gb
      ? `${p.keep.name} (${gbText(p.download_gb)}) is downloaded first. ${p.remove.name} is deleted from the drive only after it verifies.`
      : `${p.remove.name} will be deleted from the drive. ${p.keep.name} is archived. Removal requires a verified replacement.`;
    const dlg = $("#confirm");
    dlg.showModal();
    const answer = await new Promise((res) => dlg.addEventListener("close", () => res(dlg.returnValue), { once: true }));
    if (answer !== "ok") return;
  }
  const token = (initial && initial.token) || "";
  const r = await fetch(`api/replacements/${encodeURIComponent(p.id)}/${action}`, { method: "POST", headers: { "X-OMA-Token": token } });
  if (!r.ok) { alert(`Could not ${action}: ${await r.text()}`); return; }
  await pollFrontier();
}

function bindReplacements() {
  const list = $("#repl-list");
  list.addEventListener("click", (e) => {
    const b = e.target.closest("button[data-act]");
    if (!b || !lastFrontier) return;
    const p = lastFrontier.proposals[+b.dataset.i];
    if (b.dataset.act === "show") { selected = selected === p.id ? null : p.id; Frontier3D.highlight(selected ? p : null); renderReplacements(lastFrontier); return; }
    decide(p, b.dataset.act);
  });
  const hover = (e) => {
    const row = e.target.closest(".repl");
    if (!row || !lastFrontier || selected) return;
    Frontier3D.highlight(e.type === "mouseout" || e.type === "focusout" ? null : lastFrontier.proposals[+row.dataset.i]);
  };
  for (const ev of ["mouseover", "mouseout", "focusin", "focusout"]) list.addEventListener(ev, hover);
}
let frontierRequest = 0;
async function pollFrontier() {
  const request = ++frontierRequest;
  if (document.hidden) return;
  try {
    const r = await fetch(`frontier.json?context_k=${encodeURIComponent(hwCtxK)}&kwh_rate=${encodeURIComponent(hwKwhRate)}&weight_mode=${encodeURIComponent(hwWeightMode)}`);
    const d = r.ok ? await r.json() : null;
    if (d && request === frontierRequest) renderFrontier(d);
  } catch (e) { /* keep last */ }
}

/* ---------------- live network chart (canvas, smooth scrolling) ---------------- */
const SERIES = [
  { key: "archive", label: "Archive download", color: "--series-1", fill: true },
  { key: "rx", label: "System receive", color: "--series-3", fill: false },
  { key: "tx", label: "System send", color: "--series-2", fill: false },
];
const net = { samples: [], interval: 1, ymax: 1e6, hoverX: null, available: true, clockSkew: 0, disk: null };
const visibleSeries = () => SERIES.filter((s) => !prefs.hidden.includes(s.key));

/** Moving average over the last `prefs.smooth` samples (by sample count, skipping gaps). */
function smoothed(samples, key) {
  const k = prefs.smooth, out = new Array(samples.length);
  let sum = 0, n = 0;
  for (let i = 0; i < samples.length; i++) {
    const v = samples[i][key];
    if (v == null) { sum = 0; n = 0; out[i] = null; continue; }
    sum += v; n++;
    if (n > k) { sum -= samples[i - k][key]; n = k; }
    out[i] = sum / n;
  }
  return out;
}

function buildLegend() {
  $("#netlegend").innerHTML = SERIES.map((s) =>
    `<button type="button" data-key="${s.key}" style="--c:var(${s.color})" aria-pressed="${!prefs.hidden.includes(s.key)}"` +
    ` title="Show or hide this line">${s.label}<b data-v></b></button>`).join("");
  $("#netlegend").addEventListener("click", (e) => {
    const btn = e.target.closest("button");
    if (!btn) return;
    const key = btn.dataset.key, on = prefs.hidden.includes(key);
    prefs.hidden = on ? prefs.hidden.filter((k) => k !== key) : [...prefs.hidden, key];
    btn.setAttribute("aria-pressed", String(on));
    savePrefs();
    redrawNow();
  });
}
function updateLegend() {
  const n = net.samples.length;
  for (const s of SERIES) {
    const vals = smoothed(net.samples.slice(-Math.max(prefs.smooth, 1)), s.key);
    const v = n ? vals[vals.length - 1] : null;
    const el = $(`#netlegend button[data-key="${s.key}"] b`);
    if (el) el.textContent = v != null ? rate(v) : "–";
  }
}

function mergeTelemetry(t) {
  if (!t) return;
  net.interval = t.interval || 1;
  net.available = t.net_available;
  const last = net.samples.length ? net.samples[net.samples.length - 1].t : -Infinity;
  for (const s of t.samples) if (s.t > last) net.samples.push(s);
  if (net.samples.length) net.clockSkew = Date.now() / 1000 - net.samples[net.samples.length - 1].t;
  if (net.samples.length > 700) net.samples.splice(0, net.samples.length - 700);
  net.disk = t.disk;
  renderDisk(t.disk);
  updateLegend();
  $("#netnote").textContent = net.available ? "" : "System network counters are unavailable on this OS; showing archive download only.";
}

function niceMax(v) {
  if (v <= 0) return 1e6;
  const p = 10 ** Math.floor(Math.log10(v)), n = v / p;
  return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 2.5 ? 2.5 : n <= 5 ? 5 : 10) * p;
}

function drawNet(ease = true) {
  const c = $("#netchart"), box = c.parentElement, dpr = window.devicePixelRatio || 1;
  const W = box.clientWidth, H = box.clientHeight;
  if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
  const g = c.getContext("2d");
  g.setTransform(dpr, 0, 0, dpr, 0, 0);
  g.clearRect(0, 0, W, H);
  const L = 66, R = 8, T = 8, B = 20, pw = W - L - R, ph = H - T - B;
  const windowS = prefs.windowS;
  // Render slightly in the past so new samples slide in smoothly from the right edge.
  const now = Date.now() / 1000 - net.clockSkew - net.interval * 1.2;
  const t0 = now - windowS;
  const X = (t) => L + ((t - t0) / windowS) * pw;
  const first = net.samples.findIndex((s) => s.t >= t0 - 2 * net.interval - prefs.smooth);
  const vis = first < 0 ? [] : net.samples.slice(first);
  const series = visibleSeries().map((se) => ({ ...se, vals: smoothed(vis, se.key) }));
  let peak = 0;
  for (const se of series) for (let i = 0; i < vis.length; i++) if (vis[i].t >= t0 && se.vals[i] != null) peak = Math.max(peak, se.vals[i]);
  const target = niceMax(peak * 1.1);
  net.ymax = ease ? net.ymax + (target - net.ymax) * 0.08 : target; // ease the scale
  const Y = (v) => T + ph - (v / net.ymax) * ph;

  g.font = "10.5px system-ui, sans-serif"; g.fillStyle = cssVar("--text-secondary"); g.strokeStyle = cssVar("--border"); g.lineWidth = 1;
  const step = niceMax(net.ymax / 4.5);
  for (let v = 0; v <= net.ymax * 1.001; v += step) {
    const y = Math.round(Y(v)) + 0.5;
    g.beginPath(); g.moveTo(L, y); g.lineTo(W - R, y); g.stroke();
    g.textAlign = "right"; g.fillText(v ? rate(v) : "0", L - 6, y + 3);
  }
  g.textAlign = "center";
  const stepS = windowS <= 60 ? 15 : windowS <= 300 ? 60 : 120;
  for (let a = 0; a <= windowS; a += stepS) {
    g.textAlign = a === 0 ? "right" : a === windowS ? "left" : "center"; // keep edge labels inside
    g.fillText(a === 0 ? "now" : `-${a >= 60 ? a / 60 + "m" : a + "s"}`, L + pw - (a / windowS) * pw, H - 5);
  }

  g.save(); g.beginPath(); g.rect(L, T, pw, ph); g.clip();
  for (const se of [...series].reverse()) {
    const col = cssVar(se.color);
    const segs = []; let cur = [];
    vis.forEach((s, i) => { if (se.vals[i] == null) { if (cur.length) segs.push(cur); cur = []; } else cur.push([X(s.t), Y(se.vals[i])]); });
    if (cur.length) segs.push(cur);
    for (const pts of segs) {
      if (pts.length < 2) continue;
      const path = new Path2D();
      path.moveTo(pts[0][0], pts[0][1]);
      for (let i = 1; i < pts.length - 1; i++) { // midpoint quadratic smoothing of the drawn curve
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
    const t = t0 + ((net.hoverX - L) / pw) * windowS;
    let bi = 0;
    vis.forEach((s, i) => { if (Math.abs(s.t - t) < Math.abs(vis[bi].t - t)) bi = i; });
    const x = X(vis[bi].t);
    g.strokeStyle = cssVar("--text-secondary"); g.lineWidth = 1; g.setLineDash([3, 3]);
    g.beginPath(); g.moveTo(x, T); g.lineTo(x, T + ph); g.stroke(); g.setLineDash([]);
    for (const se of series) if (se.vals[bi] != null) {
      g.fillStyle = cssVar(se.color); g.strokeStyle = cssVar("--surface-1"); g.lineWidth = 2;
      g.beginPath(); g.arc(x, Y(se.vals[bi]), 4, 0, 6.3); g.fill(); g.stroke();
    }
    const ago = Math.max(0, Math.round(now - vis[bi].t + net.interval * 1.2));
    tip.innerHTML = `<b>${ago}s ago</b>${prefs.smooth > 1 ? ` · ${prefs.smooth}s average` : ""}<br>` +
      series.map((se) => `${se.label}: ${se.vals[bi] != null ? rate(se.vals[bi]) : "–"}`).join("<br>");
    tip.style.display = "block";
    tip.style.left = Math.min(x + 12, W - 200) + "px"; tip.style.top = "10px";
  } else tip.style.display = "none";
}

const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
let rafId = 0;
function frame() { drawNet(); rafId = requestAnimationFrame(frame); }
function startAnimation() {
  cancelAnimationFrame(rafId);
  if (!reducedMotion.matches) rafId = requestAnimationFrame(frame);
}
/** Redraw immediately (used after setting changes and, with reduced motion, after each sample). */
function redrawNow() { drawNet(false); updateLegend(); }
reducedMotion.addEventListener("change", () => { startAnimation(); redrawNow(); });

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
  const summary = rows.map(([, , l, v]) => `${l} ${bytes(v)}`).join(", ");
  $("#disk").innerHTML =
    `<div class="diskbar" role="img" aria-label="Disk usage: ${esc(summary)}"><i class="other" style="width:${pct(other)}%"></i><i class="arch" style="width:${pct(arch)}%"></i><i class="rem" style="width:${pct(rem)}%"></i><i class="free"></i></div>` +
    `<div class="disklist">` + rows.map(([, c, l, v]) => `<span class="sw" style="background:${c}"></span><span>${l}</span><span class="num">${bytes(v)}</span>`).join("") +
    `<span></span><span class="tot">Partition size</span><span class="num tot">${bytes(d.total)}</span></div>` +
    (after < 0 ? `<div class="banner crit">✕ Not enough space: the remaining downloads exceed free space by ${bytes(-after)}.</div>` : "");
}

/* ---------------- storage allocation ---------------- */
const STORAGE_FIELDS = ["allocation_gb", "swap_gb", "min_free_gb"];
let lastStorage = null, storageDirty = false;
const storageInput = (name) => $(`#storage-form input[name="${name}"]`);
function storageMessage(text, bad = false) {
  const el = $("#storage-msg");
  el.textContent = text;
  el.classList.toggle("bad", bad);
}
/** The form's values in GB (null = no limit), or undefined for a field that isn't a valid amount. */
function storageValue(name) {
  const el = storageInput(name);
  if (el.validity.badInput) return undefined;
  if (el.value === "") return name === "allocation_gb" ? null : undefined;
  const v = Number(el.value);
  return Number.isFinite(v) && v >= 0 ? v : undefined;
}
function storageSummary() {
  if (!lastStorage) return;
  const d = lastStorage, [alloc, swap, min] = STORAGE_FIELDS.map(storageValue);
  if (alloc === undefined || swap === undefined || min === undefined) { storageMessage("Enter each amount as a number of GB.", true); return; }
  const left = d.total_gb - d.other_gb - Math.max(alloc || 0, d.kept_planned_gb) - swap - min;
  if (left < 0) storageMessage(`Over the drive's size by ${gbText(-left)}.`, true);
  else if (alloc !== null && alloc < d.kept_gb) storageMessage(`Your models already use ${gbText(d.kept_gb)}, so ordinary downloads would pause.`, true);
  else storageMessage(`${gbText(left)} unassigned` + (d.swap_committed_gb ? ` · swap in use: ${gbText(d.swap_used_gb)} of ${gbText(d.swap_committed_gb)} needed` : ""));
}
function renderStorage(d) {
  lastStorage = d;
  for (const el of document.querySelectorAll("#storage-form input")) el.disabled = !d;
  if (!d) { storageMessage("Drive not available."); $("#storage-save").disabled = true; return; }
  if (storageDirty) return; // never overwrite what is being typed
  for (const name of STORAGE_FIELDS) { const v = d.settings[name]; storageInput(name).value = v == null ? "" : +v.toFixed(1); }
  $("#storage-save").disabled = true;
  storageSummary();
}
async function saveStorage(e) {
  e.preventDefault();
  const body = Object.fromEntries(STORAGE_FIELDS.map((n) => [n, storageValue(n)]));
  if (Object.values(body).includes(undefined)) { storageSummary(); return; }
  $("#storage-save").disabled = true;
  try {
    const r = await fetch("api/storage", { method: "POST", headers: { "Content-Type": "application/json", "X-OMA-Token": (initial && initial.token) || "" }, body: JSON.stringify(body) });
    if (!r.ok) throw new Error(r.status === 403 ? "The dashboard restarted. Reload the page, then save again." : await r.text());
    storageDirty = false;
    renderStorage(await r.json());
    storageMessage(demoMode ? "Simulated until server restart. Disk settings unchanged." : "Saved.");
    await pollFrontier();
  } catch (err) { storageMessage(`Not saved: ${err.message}`, true); $("#storage-save").disabled = false; }
}
async function pollStorage() {
  if (document.hidden || storageDirty) return;
  try { const r = await fetch("storage.json"); if (r.ok && !storageDirty) renderStorage(await r.json()); } catch (e) { /* keep last */ }
}

/* ---------------- new-model scan ---------------- */
let lastScan = null;
const DECISION_ICON = { added: "＋", suggest: "★", skip: "–", deferred: "…" };
function ago(epoch) {
  const s = Date.now() / 1000 - epoch;
  return s < 90 ? "just now" : s < 5400 ? `${Math.round(s / 60)} min ago` : s < 172800 ? `${Math.round(s / 3600)} h ago` : `${Math.round(s / 86400)} days ago`;
}
function fmtCountdown(sec) {
  if (sec <= 0) return "due now";
  const h = Math.floor(sec / 3600), m = Math.floor((sec % 3600) / 60), s = Math.floor(sec % 60);
  return `${String(h).padStart(2, "0")}:${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}`;
}
function updateScanLive() {
  const el = $("#scan-live");
  if (!el || !lastScan) return;
  const st = lastScan.live_status || { active: false, phase: "idle" };
  const intervalS = Math.max(60, (lastScan.interval_hours || 24) * 3600);
  const nextEpoch = lastScan.next_scan_epoch || (lastScan.epoch + intervalS);
  const rem = Math.max(0, nextEpoch - Date.now() / 1000);
  const frac = Math.max(0, Math.min(1, 1 - rem / intervalS));
  const R = 17, C = 2 * Math.PI * R, off = (C * (1 - frac)).toFixed(1);
  const ring = `<svg width="44" height="44" viewBox="0 0 44 44" style="vertical-align:middle;flex-shrink:0">` +
    `<circle cx="22" cy="22" r="${R}" fill="none" stroke="var(--border)" stroke-width="4"/>` +
    `<circle cx="22" cy="22" r="${R}" fill="none" stroke="${st.active ? "var(--series-2)" : "var(--series-1)"}" stroke-width="4" stroke-linecap="round" stroke-dasharray="${C.toFixed(1)}" stroke-dashoffset="${off}" transform="rotate(-90 22 22)"/>` +
    `<text x="22" y="25" text-anchor="middle" font-size="8.5" font-weight="600" fill="var(--text-primary)">${Math.round(frac * 100)}%</text></svg>`;
  if (st.active) {
    const pct = st.total > 0 ? ` (${st.done}/${st.total})` : "";
    const phaseLabel = st.phase === "hardware" ? "Compute hardware" : "LLMs";
    el.innerHTML = `<div style="display:inline-flex;align-items:center;gap:10px">${ring}<div><span class="badge b-active">Scanning ${phaseLabel}</span> ${esc(st.source || "working…")}${pct}</div></div>`;
  } else {
    el.innerHTML = `<div style="display:inline-flex;align-items:center;gap:10px">${ring}<div><span class="badge b-done">Idle</span> Next scan in <b>${fmtCountdown(rem)}</b>` +
      (lastScan.next_scan_at ? `<div class="sub" style="font-size:11px">Scheduled: ${esc(lastScan.next_scan_at.replace("T", " "))}</div>` : "") + `</div></div>`;
  }
}
function renderScan(r) {
  lastScan = r;
  if (!r) {
    $("#scan-sub").textContent = "No scan yet. Run `oma scan`, or install the daily timer with `oma service install`.";
    $("#scan-sources").innerHTML = ""; $("#scan-table").innerHTML = ""; return;
  }
  updateScanLive();
  const cs = r.candidates || [], n = (d) => cs.filter((c) => c.decision === d).length;
  const next = r.epoch + r.interval_hours * 3600 - Date.now() / 1000;
  $("#scan-sub").textContent = `Last scan ${ago(r.epoch)} · ` + (r.enabled === false ? "scanning disabled" : next > 0 ? `next in ~${Math.max(1, Math.round(next / 3600))} h` : "next scan due") +
    ` · metric: ${r.metric_label}${r.index_version ? " " + r.index_version : ""} · auto-add ${r.auto_add ? "on" : "off"} · ${n("added")} added, ${n("suggest")} suggested, ${cs.length} checked`;
  $("#scan-sources").innerHTML = (r.sources || []).map((s) => {
    const cls = s.ok ? "ok" : s.error ? "fail" : "off", mark = s.ok ? "✓" : s.error ? "✕" : "–";
    const detail = s.ok ? `${s.items} items${s.from_cache ? ", cached" : ""}` : (s.error || s.note || "");
    return `<li class="${cls}" title="${esc(detail)}"><b aria-hidden="true">${mark}</b> ${esc(s.name)} <span class="dim">${esc(detail.length > 40 ? detail.slice(0, 40) + "…" : detail)}</span></li>`;
  }).join("");
  const rows = prefs.scanFilter === "all" ? cs : cs.filter((c) => c.decision === "added" || c.decision === "suggest");
  if (!rows.length) {
    $("#scan-table").innerHTML = `<div class="sub">No new model beats the current frontier${cs.length ? ` (${cs.length} checked; choose “All” to see why each was skipped)` : ""}.</div>`;
    return;
  }
  const hf = (repo) => `https://huggingface.co/${repo}`;
  $("#scan-table").innerHTML = `<table class="scan"><thead><tr><th>Decision</th><th>Model</th><th class="n">Score</th><th class="n">Download</th><th class="n">pts / 100 GB</th><th>Why</th></tr></thead><tbody>` +
    rows.map((c) => {
      const checks = (c.checks || []).filter((k) => k.available).map((k) => `${k.source}${k.matches ? " ✓" : ""}`).join(", ");
      const size = c.gb ? `<a href="${esc(hf(c.repo))}" rel="noreferrer" title="${esc(`${c.repo} · ${c.quant}` + (checks ? ` · also on ${checks}` : ""))}">${bytes(c.gb * 1e9)}</a>` :
        c.estimated_gb ? `≈${bytes(c.estimated_gb * 1e9)}` : "–";
      return `<tr><td><span class="badge b-${c.decision}"><i aria-hidden="true">${DECISION_ICON[c.decision] || ""}</i>${c.decision}</span></td>
        <td><a href="${esc(hf(c.upstream))}" rel="noreferrer">${esc(c.name)}</a></td>
        <td class="n"><a href="${esc(c.score_url || "#")}" rel="noreferrer" title="${esc(c.score_source)}">${c.score}</a></td>
        <td class="n">${size}</td><td class="n">${c.pts_per_100gb ?? "–"}</td><td class="why">${esc(c.reason)}</td></tr>`;
    }).join("") + "</tbody></table>";
}
async function pollScan() {
  if (document.hidden) return;
  try { const r = await fetch("scan.json"); renderScan(r.ok ? await r.json() : null); } catch (e) { /* keep last */ }
}

/* ---------------- settings controls ---------------- */
function bindControls() {
  $("#storage-form").addEventListener("submit", saveStorage);
  $("#storage-form").addEventListener("input", () => { storageDirty = true; $("#storage-save").disabled = false; storageSummary(); });
  const check = (name, value) => { const el = document.querySelector(`input[name="${name}"][value="${value}"]`); if (el) el.checked = true; };
  check("theme", theme);
  check("units", prefs.units);
  check("win", String(prefs.windowS));
  check("scanfilter", prefs.scanFilter);
  check("view3d", prefs.view3d);
  document.querySelectorAll('input[name="view3d"]').forEach((el) => el.addEventListener("change", () => {
    prefs.view3d = el.value; savePrefs(); Frontier3D.setView(el.value);
  }));
  $("#hide-done").checked = !!prefs.hideDone;
  $("#smooth").value = prefs.smooth;
  const smoothLabel = () => ($("#smooth-out").textContent = prefs.smooth > 1 ? `${prefs.smooth} s` : "off");
  smoothLabel();

  document.querySelectorAll('input[name="theme"]').forEach((el) => el.addEventListener("change", () => {
    prefs.theme = el.value;
    applyTheme(el.value);
    savePrefs();
    if (boot.urlTheme) { // an explicit choice replaces the ?theme= override from the URL
      const url = new URL(location.href);
      url.searchParams.delete("theme");
      history.replaceState(null, "", url);
      boot.urlTheme = null;
    }
    redrawNow(); // canvas colors are read from CSS variables
  }));
  document.querySelectorAll('input[name="units"]').forEach((el) => el.addEventListener("change", () => {
    prefs.units = el.value; savePrefs(); renderState(lastState); redrawNow();
  }));
  document.querySelectorAll('input[name="win"]').forEach((el) => el.addEventListener("change", () => {
    prefs.windowS = +el.value; savePrefs(); redrawNow();
  }));
  document.querySelectorAll('input[name="scanfilter"]').forEach((el) => el.addEventListener("change", () => {
    prefs.scanFilter = el.value; savePrefs(); renderScan(lastScan);
  }));
  $("#hide-done").addEventListener("change", (e) => {
    prefs.hideDone = e.target.checked; savePrefs(); renderState(lastState);
  });
  $("#smooth").addEventListener("input", (e) => {
    prefs.smooth = +e.target.value; smoothLabel(); savePrefs(); redrawNow();
  });
  // If the OS theme changes while on "Auto", repaint the canvas with the new colors.
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", () => { if (theme === "system") redrawNow(); });
}

/* ---------------- polling ---------------- */
async function poll() {
  if (document.hidden) return;
  try { const r = await fetch("state.json"); renderState(r.ok ? await r.json() : null); } catch (e) { renderState(null); }
  try { $("#events").textContent = (await (await fetch("events")).text()).replace(/^(\d{4}-\d\d-\d\d)T/gm, "").replace(/ {2,}/g, "  "); } catch (e) { /* keep last */ }
}
async function pollNet() {
  if (document.hidden) return;
  try { mergeTelemetry(await (await fetch("telemetry.json")).json()); } catch (e) { return; }
  if (reducedMotion.matches) redrawNow();
}
document.addEventListener("visibilitychange", () => { if (!document.hidden) { poll(); pollNet(); } });

const canvas = $("#netchart");
canvas.addEventListener("mousemove", (e) => { net.hoverX = e.offsetX; if (reducedMotion.matches) redrawNow(); });
canvas.addEventListener("mouseleave", () => { net.hoverX = null; if (reducedMotion.matches) redrawNow(); });

/* ---------------- start ---------------- */
bindControls();
buildLegend();
const initial = JSON.parse(($("#initial") || { textContent: "{}" }).textContent || "{}");
const demoMode = initial.mode === "demo";
if (demoMode) {
  $("#demo-decisions").hidden = false;
  $("#confirm-title").textContent = "Simulate approval?";
  $("#confirm-ok").textContent = "Simulate approval";
  $("#storage-save").textContent = "Simulate allocation";
}
renderState(initial.state);
Frontier3D.attach($("#f3d"), $("#f3tip"), (id) => highlightRugTicks(id));
Frontier3D.setView(prefs.view3d);
for (const tblId of ["#ptable", "#hwtable"]) {
  const t = $(tblId);
  if (t) {
    t.addEventListener("mouseover", (e) => { const r = e.target.closest("tr[data-item-id]"); if (r) highlightRugTicks(r.dataset.itemId); });
    t.addEventListener("mouseleave", () => highlightRugTicks(null));
  }
}
const showHwEl = $("#show-hw");
if (showHwEl) showHwEl.addEventListener("change", () => Frontier3D.setShowHardware(showHwEl.checked));
const wheelZoomEl = $("#wheel-zoom");
if (wheelZoomEl) wheelZoomEl.addEventListener("change", () => Frontier3D.setWheelZoom(wheelZoomEl.checked));
const wModeEl = $("#w-mode");
if (wModeEl) wModeEl.addEventListener("change", (e) => {
  if (e.target && e.target.name === "wmode") { hwWeightMode = e.target.value || "anderson"; selectedPairIdx = null; Frontier3D.highlightPair(null); pollFrontier(); }
});
const ctxEl = $("#ctx-len");
if (ctxEl) ctxEl.addEventListener("change", (e) => {
  if (e.target && e.target.name === "ctxlen") { hwCtxK = +e.target.value || 8; selectedPairIdx = null; Frontier3D.highlightPair(null); pollFrontier(); }
});
const kwhEl = $("#kwh-rate"), kwhOut = $("#kwh-out"), kwhCity = $("#kwh-city");
let kwhTimer = null;
if (kwhEl) {
  const onKwh = () => {
    const v = parseFloat(kwhEl.value);
    if (Number.isNaN(v)) return;
    hwKwhRate = v;
    if (kwhOut) kwhOut.textContent = `$${v.toFixed(2)}`;
    if (kwhCity) kwhCity.value = "custom";
    clearTimeout(kwhTimer);
    kwhTimer = setTimeout(() => pollFrontier(), 100);
  };
  kwhEl.addEventListener("input", onKwh);
  kwhEl.addEventListener("change", onKwh);
}
if (kwhCity) {
  kwhCity.addEventListener("change", () => {
    if (kwhCity.value === "custom") return;
    const v = parseFloat(kwhCity.value);
    if (Number.isNaN(v)) return;
    hwKwhRate = v;
    if (kwhEl) kwhEl.value = v.toFixed(2);
    if (kwhOut) kwhOut.textContent = `$${v.toFixed(2)}`;
    clearTimeout(kwhTimer);
    pollFrontier();
  });
}
const hwPairsTbl = $("#hw-pairs-table");
if (hwPairsTbl) {
  hwPairsTbl.addEventListener("click", (e) => {
    const th = e.target.closest("th[data-sort]");
    if (th && lastFrontier && lastFrontier.hardware) {
      const col = th.dataset.sort;
      if (pairSortCol === col) pairSortDir = -pairSortDir;
      else { pairSortCol = col; pairSortDir = col === "llm_name" || col === "hw_name" ? 1 : -1; }
      selectedPairIdx = null;
      Frontier3D.highlightPair(null);
      renderHardware(lastFrontier.hardware);
      return;
    }
    const row = e.target.closest("tr[data-pi]");
    if (!row || !lastFrontier || !lastFrontier.hardware) return;
    const idx = +row.dataset.pi;
    const list = lastFrontier.hardware._sortedPairs || lastFrontier.hardware.pairs;
    selectedPairIdx = selectedPairIdx === idx ? null : idx;
    Frontier3D.highlightPair(selectedPairIdx != null ? list[selectedPairIdx] : null);
    renderHardware(lastFrontier.hardware);
  });
  hwPairsTbl.addEventListener("mouseover", (e) => {
    const row = e.target.closest("tr[data-pi]");
    if (!row || selectedPairIdx != null || !lastFrontier || !lastFrontier.hardware) return;
    const list = lastFrontier.hardware._sortedPairs || lastFrontier.hardware.pairs;
    Frontier3D.highlightPair(list[+row.dataset.pi]);
  });
  hwPairsTbl.addEventListener("mouseleave", () => {
    if (selectedPairIdx == null) Frontier3D.highlightPair(null);
  });
}
bindReplacements();
bindPcaTooltips();
renderFrontier(initial.frontier);
renderScan(initial.scan);
renderStorage(initial.storage);
mergeTelemetry(initial.telemetry);
if (initial.events) $("#events").textContent = initial.events.join("\n").replace(/^(\d{4}-\d\d-\d\d)T/gm, "").replace(/ {2,}/g, "  ");
drawNet(false); // first frame synchronously at the right scale (complete page on first paint)
startAnimation();
setTimeout(() => $(".viz-root").classList.add("ready"), 50); // enable transitions after first paint
setInterval(poll, 2000);
setInterval(pollNet, 1000);
setInterval(pollScan, 5000);
setInterval(pollStorage, 10000);
setInterval(updateScanLive, 1000);
setInterval(pollFrontier, 30000);
