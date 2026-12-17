"use strict";
/*
 * 3D aligned dual-shell frontier view (BOTH shells oriented upward):
 *   - X (aligned cost/footprint): LLM log10(required VRAM GB) vs. Hardware log10(3-yr TCO $).
 *   - Y (shared): log2(VRAM GB) — LLM required_vram_gb vs. Hardware usable_vram_gb.
 *   - Z (shared 0-100 upward): LLM AI Performance Index vs. Hardware AI Compute Performance Index.
 *   - Close valid pairs (usable_vram >= required_vram) directly represent most efficient spend.
 */
window.Frontier3D = (() => {
  const VIEWS = { "3d": [-0.55, 0.32], storage: [0, 0], vram: [-Math.PI / 2, 0], top: [0, Math.PI / 2 - 0.0001] };
  const st = {
    data: null, yaw: VIEWS["3d"][0], pitch: VIEWS["3d"][1], zoom: 1, target: null,
    highlight: null, highlightPair: null, showHardware: true, wheelZoom: false,
    hover: null, drag: null, canvas: null, tip: null, onHover: null,
  };
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  const cssVar = (n) => getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(n).trim();
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const gb = (v) => (v >= 1000 ? (v / 1000).toFixed(2) + " TB" : v >= 10 ? v.toFixed(0) + " GB" : v.toFixed(1) + " GB");
  const usd = (v) => "$" + Math.round(v).toLocaleString("en-US");

  function ranges(d) {
    const hw = st.showHardware && d.hardware && d.hardware.systems ? d.hardware.systems : [];
    const idxMap = (d.hardware && d.hardware.llm_indices) || {};
    const aligned = Boolean(hw.length && d.hardware && d.hardware.llm_surface);
    const pad = (a, b, f) => [a - (b - a) * f - 0.05, b + (b - a) * f + 0.05];

    if (aligned) {
      const lx = d.points.map((p) => Math.log10(Math.max((idxMap[p.id] && idxMap[p.id].required_vram_gb) || p.vram_gb, 0.1)));
      const ly = d.points.map((p) => Math.log2(Math.max((idxMap[p.id] && idxMap[p.id].required_vram_gb) || p.vram_gb, 0.5)))
        .concat(hw.map((s) => Math.log2(Math.max(s.usable_vram_gb ?? s.vram_gb, 0.5))));
      const hx = hw.map((s) => Math.log10(Math.max(s.tco_3yr_usd ?? s.price_usd, 1)));
      const allZ = d.points.map((p) => (idxMap[p.id] && idxMap[p.id].ai_perf_index) ?? 50)
        .concat(hw.map((s) => s.compute_perf_index ?? 50));
      const zMin = Math.max(0, Math.floor((Math.min(...allZ) - 5) / 5) * 5);
      const zMax = Math.min(100, Math.ceil((Math.max(...allZ) + 5) / 5) * 5);
      return {
        aligned: true,
        x: pad(Math.min(...lx), Math.max(...lx), 0.06),
        y: [Math.min(...ly) - (Math.max(...ly) - Math.min(...ly)) * 0.06 - 0.15, Math.max(...ly) + (Math.max(...ly) - Math.min(...ly)) * 0.06 + 0.15],
        z: [zMin, Math.max(zMin + 10, zMax)],
        hwX: pad(Math.min(...hx), Math.max(...hx), 0.06),
      };
    }
    const lx = d.points.map((p) => Math.log10(Math.max(p.storage_gb, 0.1)));
    const ly = d.points.map((p) => Math.log10(Math.max(p.vram_gb, 0.1)));
    const zz = d.points.map((p) => p.score);
    return {
      aligned: false,
      x: pad(Math.min(...lx), Math.max(...lx), 0.06),
      y: pad(Math.min(...ly), Math.max(...ly), 0.06),
      z: [Math.max(0, Math.min(...zz) - 3), Math.max(...zz) + 3],
      hwX: null,
    };
  }
  function unitLlm(r, xVal, yVal, zVal) {
    const ux = (Math.log10(Math.max(xVal, 0.1)) - r.x[0]) / (r.x[1] - r.x[0]) - 0.5;
    const uy = ((r.aligned ? Math.log2(Math.max(yVal, 0.5)) : Math.log10(Math.max(yVal, 0.1))) - r.y[0]) / (r.y[1] - r.y[0]) - 0.5;
    const uz = (zVal - r.z[0]) / (r.z[1] - r.z[0]) - 0.5;
    return [ux, uy, uz];
  }
  function unitHw(r, tco3yr, usableVram, cIdx) {
    const ux = (Math.log10(Math.max(tco3yr, 1)) - r.hwX[0]) / (r.hwX[1] - r.hwX[0]) - 0.5;
    const uy = (Math.log2(Math.max(usableVram, 0.5)) - r.y[0]) / (r.y[1] - r.y[0]) - 0.5;
    const uz = (cIdx - r.z[0]) / (r.z[1] - r.z[0]) - 0.5; // SAME upward direction on tight Z range
    return [ux, uy, uz];
  }
  function projector(W, H) {
    const cy = Math.cos(st.yaw), sy = Math.sin(st.yaw), cp = Math.cos(st.pitch), sp = Math.sin(st.pitch);
    const scale = Math.min(W * 0.64, H * 0.88) * st.zoom, D = 3.2;
    return ([x, y, z]) => {
      const zs = z * 1.12; // crisp vertical relief so stepped shells are never squashed
      const x1 = x * cy - y * sy, y1 = x * sy + y * cy;
      const up = zs * cp - y1 * sp, depth = zs * sp + y1 * cp;
      const f = D / (D + depth);
      return [W / 2 + x1 * f * scale, H * 0.48 - up * f * scale, depth];
    };
  }

  function draw() {
    const c = st.canvas, d = st.data;
    if (!c || !d) return;
    const dpr = window.devicePixelRatio || 1, W = c.clientWidth, H = c.clientHeight;
    if (c.width !== Math.round(W * dpr) || c.height !== Math.round(H * dpr)) { c.width = Math.round(W * dpr); c.height = Math.round(H * dpr); }
    const g = c.getContext("2d");
    g.setTransform(dpr, 0, 0, dpr, 0, 0);
    g.clearRect(0, 0, W, H);
    if (!d.points.length) {
      g.fillStyle = cssVar("--text-secondary"); g.font = "13px system-ui"; g.textAlign = "center";
      g.fillText("No scored models yet: scores arrive with the first scan.", W / 2, H / 2); return;
    }
    const r = ranges(d), P = projector(W, H);
    const U = (x, y, z) => P(unitLlm(r, x, y, z));
    const UH = (tco, vram, idx) => P(unitHw(r, tco, vram, idx));
    const ink = cssVar("--text-secondary"), border = cssVar("--border");
    const hasHw = Boolean(r.aligned && st.showHardware && d.hardware && d.hardware.systems && d.hardware.systems.length);
    const idxMap = (d.hardware && d.hardware.llm_indices) || {};
    g.font = "10.5px system-ui, sans-serif"; g.lineWidth = 1;

    // Floor grid & Z ticks.
    const xTicks = [1, 3, 10, 30, 100, 300, 1000];
    const yTicks = [4, 8, 16, 32, 64, 128, 256, 512];
    const inX = xTicks.filter((t) => Math.log10(t) > r.x[0] && Math.log10(t) < r.x[1]);
    const inY = yTicks.filter((t) => (r.aligned ? Math.log2(t) : Math.log10(t)) > r.y[0] && (r.aligned ? Math.log2(t) : Math.log10(t)) < r.y[1]);
    const sx = (u) => 10 ** (r.x[0] + (u + 0.5) * (r.x[1] - r.x[0]));
    const sv = (u) => r.aligned ? 2 ** (r.y[0] + (u + 0.5) * (r.y[1] - r.y[0])) : 10 ** (r.y[0] + (u + 0.5) * (r.y[1] - r.y[0]));
    const z0 = r.z[0], z1 = r.z[1];
    const line = (a, b, col, dash) => { g.strokeStyle = col; g.setLineDash(dash || []); g.beginPath(); g.moveTo(a[0], a[1]); g.lineTo(b[0], b[1]); g.stroke(); g.setLineDash([]); };
    for (const t of inX) { line(U(t, sv(-0.5), z0), U(t, sv(0.5), z0), border); const q = U(t, sv(-0.5), z0); g.fillStyle = ink; g.textAlign = "center"; g.fillText(gb(t), q[0], q[1] + 13); }
    for (const t of inY) { line(U(sx(-0.5), t, z0), U(sx(0.5), t, z0), border); const q = U(sx(0.5), t, z0); g.fillStyle = ink; g.textAlign = "left"; g.fillText(gb(t), q[0] + 5, q[1] + 4); }
    const step = z1 - z0 > 40 ? 10 : 5;
    for (let z = Math.ceil(z0 / step) * step; z <= z1; z += step) {
      line(U(sx(-0.5), sv(0.5), z), U(sx(0.5), sv(0.5), z), border, [2, 3]);
      const q = U(sx(-0.5), sv(0.5), z); g.fillStyle = ink; g.textAlign = "right"; g.fillText(String(z), q[0] - 5, q[1] + 3);
    }
    const lab = (p, text, align) => { g.fillStyle = ink; g.textAlign = align; g.fillText(text, p[0], p[1]); };
    lab(U(sx(0), sv(-0.5), z0).map((v, i) => v + (i === 1 ? 42 : 0)), hasHw ? "Cost / Footprint: LLM req VRAM (GB) vs. HW 3-yr TCO ($)" : "Storage (GB, log)", "center");
    lab(U(sx(0.5), sv(0), z0).map((v, i) => v + (i === 0 ? 36 : 22)), "VRAM (GB, log2)", "left");
    lab(U(sx(-0.5), sv(0.5), z1).map((v, i) => v + (i === 1 ? -12 : 0)), hasHw ? "Performance Index (50+15z ↑)" : (d.metric_label || "Score"), "center");

    // Collect polygons from both upward-oriented stepped shells.
    const polys = [];
    const fillLlm = cssVar("--series-1");
    const fillHw = cssVar("--good") || "#10b981";
    const s = hasHw ? d.hardware.llm_surface : d.surface;
    if (s && s.xs.length) {
      const X = [...s.xs, sx(0.5)], Y = [...s.ys, sv(0.5)];
      for (let i = 0; i < s.xs.length; i++) for (let j = 0; j < s.ys.length; j++) {
        const z = s.z[i][j];
        if (z == null) continue;
        polys.push({ col: fillLlm, pts: [U(X[i], Y[j], z), U(X[i + 1], Y[j], z), U(X[i + 1], Y[j + 1], z), U(X[i], Y[j + 1], z)] });
        const zn = i + 1 < s.xs.length ? s.z[i + 1][j] : null, zm = j + 1 < s.ys.length ? s.z[i][j + 1] : null;
        if (zn != null && zn !== z) polys.push({ col: fillLlm, pts: [U(X[i + 1], Y[j], z), U(X[i + 1], Y[j + 1], z), U(X[i + 1], Y[j + 1], zn), U(X[i + 1], Y[j], zn)] });
        if (zm != null && zm !== z) polys.push({ col: fillLlm, pts: [U(X[i], Y[j + 1], z), U(X[i + 1], Y[j + 1], z), U(X[i + 1], Y[j + 1], zm), U(X[i], Y[j + 1], zm)] });
      }
    }
    if (hasHw && d.hardware.surface && d.hardware.surface.xs.length) {
      const hs = d.hardware.surface;
      const hxMax = 10 ** r.hwX[1];
      const hyMin = 2 ** r.y[0];
      const HX = [...hs.xs, hxMax];
      const HY = [hyMin, ...hs.ys];
      for (let i = 0; i < hs.xs.length; i++) for (let j = 0; j < hs.ys.length; j++) {
        const z = hs.z[i][j];
        if (z == null) continue;
        const y0 = HY[j], y1 = HY[j + 1];
        polys.push({ col: fillHw, pts: [UH(HX[i], y0, z), UH(HX[i + 1], y0, z), UH(HX[i + 1], y1, z), UH(HX[i], y1, z)] });
        const zn = i + 1 < hs.xs.length ? hs.z[i + 1][j] : null;
        const zm = j > 0 ? hs.z[i][j - 1] : null;
        if (zn != null && zn !== z) polys.push({ col: fillHw, pts: [UH(HX[i + 1], y0, z), UH(HX[i + 1], y1, z), UH(HX[i + 1], y1, zn), UH(HX[i + 1], y0, zn)] });
        if (zm != null && zm !== z) polys.push({ col: fillHw, pts: [UH(HX[i], y0, z), UH(HX[i + 1], y0, z), UH(HX[i + 1], y0, zm), UH(HX[i], y0, zm)] });
      }
    }
    polys.sort((a, b) => b.pts.reduce((t, p) => t + p[2], 0) - a.pts.reduce((t, p) => t + p[2], 0));
    for (const { col, pts: poly } of polys) {
      g.beginPath(); g.moveTo(poly[0][0], poly[0][1]); for (const p of poly.slice(1)) g.lineTo(p[0], p[1]); g.closePath();
      g.globalAlpha = st.highlight || st.highlightPair ? 0.09 : 0.17; g.fillStyle = col; g.fill();
      g.globalAlpha = st.highlight || st.highlightPair ? 0.08 : 0.16; g.strokeStyle = col; g.stroke(); g.globalAlpha = 1;
    }

    // Project points (both drop downward to z = 0 floor).
    const llmPts = d.points.map((p) => {
      const m = idxMap[p.id];
      const xv = hasHw ? ((m && m.required_vram_gb) || p.vram_gb) : p.storage_gb;
      const yv = hasHw ? ((m && m.required_vram_gb) || p.vram_gb) : p.vram_gb;
      const zv = hasHw ? ((m && m.ai_perf_index) ?? 50) : p.score;
      return { kind: "llm", p: { ...p, ai_perf_index: m && m.ai_perf_index, required_vram_gb: m && m.required_vram_gb }, s: U(xv, yv, zv), f: U(xv, yv, z0) };
    });
    const hwPts = hasHw
      ? d.hardware.systems.map((h) => ({
          kind: "hw", p: h,
          s: UH(h.tco_3yr_usd ?? h.price_usd, h.usable_vram_gb ?? h.vram_gb, h.compute_perf_index ?? 50),
          f: UH(h.tco_3yr_usd ?? h.price_usd, h.usable_vram_gb ?? h.vram_gb, z0),
        }))
      : [];
    const llmById = new Map(llmPts.map((x) => [x.p.id, x]));
    const hwById = new Map(hwPts.map((x) => [x.p.id, x]));

    // Closest strictly-fitting value-pair connectors.
    if (hasHw && d.hardware.pairs && d.hardware.pairs.length && !st.highlight) {
      const pairCol = cssVar("--series-2") || "#f59e0b";
      const pairsToDraw = st.highlightPair ? [st.highlightPair] : d.hardware.pairs.filter((pr) => pr.near_tie || pr.rank === 1);
      for (const pr of pairsToDraw) {
        if (pr.fits === false || (pr.hw_usable_vram_gb != null && pr.llm_required_vram_gb != null && pr.hw_usable_vram_gb < pr.llm_required_vram_gb)) continue;
        const a = llmById.get(pr.llm_id), b = hwById.get(pr.hw_id);
        if (!a || !b) continue;
        g.lineWidth = st.highlightPair || pr.rank === 1 ? 2.4 : 1.6;
        g.globalAlpha = st.highlightPair || pr.rank === 1 ? 0.95 : 0.65;
        line(a.s, b.s, pairCol, pr.rank === 1 || st.highlightPair ? [] : [5, 4]);
        g.globalAlpha = 1; g.lineWidth = 1;
      }
    }

    const hl = st.highlight, ids = hl ? new Set([hl.remove.id, hl.keep.id]) : null;
    const hp = st.highlightPair;
    const allPts = [...llmPts, ...hwPts].sort((a, b) => b.s[2] - a.s[2]);
    st.screen = allPts;
    const boxes = [];
    const freeLabel = (x, y, text) => {
      const w = text.length * 6.2, b = [x, y - 10, x + w, y + 2];
      if (boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1])) return false;
      boxes.push(b); return true;
    };
    for (const item of allPts) {
      const { kind, p, s: q, f } = item;
      const dim = (ids && (kind !== "llm" || !ids.has(p.id))) ||
        (hp && !((kind === "llm" && p.id === hp.llm_id) || (kind === "hw" && p.id === hp.hw_id)));
      g.globalAlpha = dim ? 0.22 : 1;
      line(q, f, border, [2, 2]);
      g.lineWidth = 2; g.beginPath();
      if (kind === "hw") {
        const sz = p.on_shell ? 5 : 4;
        g.rect(q[0] - sz, q[1] - sz, sz * 2, sz * 2);
        if (p.inside_shell) { g.fillStyle = cssVar("--surface-1"); g.fill(); g.strokeStyle = fillHw; g.stroke(); }
        else { g.fillStyle = fillHw; g.fill(); g.strokeStyle = cssVar("--surface-1"); g.stroke(); }
      } else {
        const col = p.kind === "candidate" ? cssVar("--series-2") : p.kind === "reference" ? cssVar("--muted") : fillLlm;
        if (p.kind === "candidate") { g.moveTo(q[0], q[1] - 6); g.lineTo(q[0] + 6, q[1]); g.lineTo(q[0], q[1] + 6); g.lineTo(q[0] - 6, q[1]); g.closePath(); }
        else g.arc(q[0], q[1], p.kind === "reference" ? 3.5 : 5, 0, 6.3);
        if (p.inside_shell) { g.fillStyle = cssVar("--surface-1"); g.fill(); g.strokeStyle = cssVar("--muted"); g.stroke(); }
        else { g.fillStyle = col; g.fill(); g.strokeStyle = cssVar("--surface-1"); g.stroke(); }
      }
      g.lineWidth = 1;
      const showLbl = (kind === "llm" && ((p.on_shell && !hl && !hp) || (ids && ids.has(p.id)) || (hp && p.id === hp.llm_id))) ||
        (kind === "hw" && ((p.on_shell && !hl && !hp) || (hp && p.id === hp.hw_id)));
      if (showLbl && freeLabel(q[0] + 8, q[1] - 6, p.name)) {
        g.fillStyle = kind === "hw" ? fillHw : cssVar("--text-primary");
        g.textAlign = "left"; g.fillText(p.name, q[0] + 8, q[1] - 6);
      }
      g.globalAlpha = 1;
    }
    if (hl) {
      const a = llmById.get(hl.remove.id), b = llmById.get(hl.keep.id);
      const ring = (x, col, text) => { if (!x) return; g.lineWidth = 2.5; g.strokeStyle = col; g.beginPath(); g.arc(x.s[0], x.s[1], 11, 0, 6.3); g.stroke();
        g.fillStyle = col; g.font = "600 11px system-ui"; g.textAlign = "left"; g.fillText(text, x.s[0] + 14, x.s[1] + 14); g.font = "10.5px system-ui"; g.lineWidth = 1; };
      if (a && b) line(a.s, b.s, cssVar("--text-secondary"), [5, 4]);
      ring(a, cssVar("--critical"), "inside the shell: delete after replacement");
      ring(b, cssVar("--good"), "replacement");
    }
    if (st.hover) {
      const { kind, p } = st.hover;
      if (kind === "hw") {
        st.tip.innerHTML = `<b>${esc(p.name)}</b> (${esc(p.vendor)})<br>` +
          `AI Compute Index: <b>${p.compute_perf_index ?? "—"}</b> · Hosted Perf Index: <b>${p.hosted_perf_index ?? "—"}</b> / 100<br>` +
          (p.best_model_name ? `Best-Fit Model: <b>${esc(p.best_model_name)}</b> (Intel ${p.hosted_intel}, ~${p.hosted_tok_s} tok/s, TTFT ${p.hosted_ttft_s}s${p.hosted_below_floor ? ", <10 tok/s" : ""})<br>` : "") +
          `Price: ${usd(p.price_usd)} · 3-yr TCO: ${p.tco_monthly_usd ? usd(p.tco_monthly_usd) + "/mo" : "—"}` +
          (p.hosted_api_tier ? ` · Break-even (${esc(p.hosted_api_tier)}): ${p.hosted_breakeven_months != null ? p.hosted_breakeven_months + " mo" : "n/a"}` : "") + `<br>` +
          `Usable VRAM: ${gb(p.usable_vram_gb ?? p.vram_gb)} / ${gb(p.vram_gb)}${p.unified_memory ? " (U)" : ""} · ${p.mem_bw_gbs} GB/s · ${p.fp16_tflops ?? "—"} TF`;
      } else {
        st.tip.innerHTML = `<b>${esc(p.name)}</b><br>` +
          `AI Perf Index: <b>${p.ai_perf_index ?? "—"}</b> / 100 · Score: ${p.score}<br>` +
          `Req VRAM: ${gb(p.required_vram_gb ?? p.vram_gb)} · Storage: ${gb(p.storage_gb)}<br>` +
          (p.kind === "candidate" ? "Candidate (not archived)" : p.kind === "reference" ? "Reference only" : p.on_shell ? "On the frontier surface" : "Inside the shell");
      }
      st.tip.style.display = "block";
      st.tip.style.left = Math.min(st.hover.s[0] + 12, W - 250) + "px"; st.tip.style.top = Math.max(0, st.hover.s[1] - 10) + "px";
    } else if (st.tip) st.tip.style.display = "none";
  }

  function animate() {
    if (!st.target) return;
    const k = reduced.matches ? 1 : 0.18;
    st.yaw += (st.target[0] - st.yaw) * k; st.pitch += (st.target[1] - st.pitch) * k;
    if (Math.abs(st.target[0] - st.yaw) + Math.abs(st.target[1] - st.pitch) < 0.002) { st.yaw = st.target[0]; st.pitch = st.target[1]; st.target = null; }
    draw();
    if (st.target) requestAnimationFrame(animate);
  }
  function setView(name) { st.target = VIEWS[name] || VIEWS["3d"]; st.zoom = 1; animate(); }

  function attach(canvas, tip, onHover) {
    st.canvas = canvas; st.tip = tip; st.onHover = onHover || null;
    canvas.addEventListener("pointerdown", (e) => { st.drag = [e.clientX, e.clientY, st.yaw, st.pitch]; canvas.setPointerCapture(e.pointerId); });
    canvas.addEventListener("pointermove", (e) => {
      if (st.drag) {
        st.yaw = st.drag[2] + (e.clientX - st.drag[0]) * 0.008;
        st.pitch = Math.max(-0.1, Math.min(Math.PI / 2 - 0.0001, st.drag[3] + (e.clientY - st.drag[1]) * 0.008));
        st.target = null; st.hover = null; draw(); return;
      }
      const rect = canvas.getBoundingClientRect(), x = e.clientX - rect.left, y = e.clientY - rect.top;
      let best = null, bd = 14;
      for (const s of st.screen || []) { const dd = Math.hypot(s.s[0] - x, s.s[1] - y); if (dd < bd) { bd = dd; best = s; } }
      if (best !== st.hover) {
        st.hover = best;
        if (st.onHover) st.onHover(best ? best.p.id : null);
        draw();
      }
    });
    const end = () => { st.drag = null; };
    canvas.addEventListener("pointerup", end); canvas.addEventListener("pointercancel", end);
    canvas.addEventListener("pointerleave", () => { if (st.hover) { st.hover = null; if (st.onHover) st.onHover(null); draw(); } });
    canvas.addEventListener("wheel", (e) => {
      if (!e.ctrlKey && !st.wheelZoom) return; // pass normal wheel events through to page scroll
      e.preventDefault();
      st.zoom = Math.max(0.5, Math.min(3, st.zoom * (e.deltaY < 0 ? 1.1 : 0.9)));
      draw();
    }, { passive: false });
    canvas.addEventListener("keydown", (e) => {
      const m = { ArrowLeft: [-0.12, 0], ArrowRight: [0.12, 0], ArrowUp: [0, -0.08], ArrowDown: [0, 0.08] }[e.key];
      if (m) { e.preventDefault(); st.yaw += m[0]; st.pitch = Math.max(-0.1, Math.min(Math.PI / 2 - 0.0001, st.pitch + m[1])); st.target = null; draw(); }
      if (e.key === "+" || e.key === "=") { st.zoom = Math.min(3, st.zoom * 1.1); draw(); }
      if (e.key === "-") { st.zoom = Math.max(0.5, st.zoom * 0.9); draw(); }
    });
    new ResizeObserver(() => draw()).observe(canvas);
    window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", draw);
  }

  function setData(d) { st.data = d; draw(); }
  function setShowHardware(v) { st.showHardware = Boolean(v); draw(); }
  function setWheelZoom(v) { st.wheelZoom = Boolean(v); }
  function highlight(p) {
    st.highlight = p;
    if (p && !reduced.matches && st.pitch < 0.2) setView("3d"); else draw();
  }
  function highlightPair(p) { st.highlightPair = p; draw(); }
  return { attach, setData, setView, setShowHardware, setWheelZoom, highlight, highlightPair, redraw: draw };
})();
