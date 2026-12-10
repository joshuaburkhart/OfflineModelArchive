"use strict";
/*
 * 3D frontier view: x = storage (log GB), y = estimated VRAM (log GB), z = score.
 * The Pareto frontier is drawn as a translucent staircase surface. Dependency-free canvas 2D
 * with a small perspective projection; drag to orbit, wheel to zoom, arrow keys to rotate.
 */
window.Frontier3D = (() => {
  const VIEWS = { "3d": [-0.55, 0.32], storage: [0, 0], vram: [-Math.PI / 2, 0], top: [0, Math.PI / 2 - 0.0001] };
  const st = { data: null, yaw: VIEWS["3d"][0], pitch: VIEWS["3d"][1], zoom: 1, target: null, highlight: null,
    hover: null, drag: null, canvas: null, tip: null, onChange: null };
  const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");
  const cssVar = (n) => getComputedStyle(document.querySelector(".viz-root")).getPropertyValue(n).trim();
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
  const gb = (v) => (v >= 1000 ? (v / 1000).toFixed(2) + " TB" : v >= 10 ? v.toFixed(0) + " GB" : v.toFixed(1) + " GB");

  function ranges(d) {
    const pts = d.points;
    const lx = pts.map((p) => Math.log10(p.storage_gb)), ly = pts.map((p) => Math.log10(p.vram_gb)), zz = pts.map((p) => p.score);
    const pad = (a, b, f) => [a - (b - a) * f - 0.05, b + (b - a) * f + 0.05];
    return { x: pad(Math.min(...lx), Math.max(...lx), 0.06), y: pad(Math.min(...ly), Math.max(...ly), 0.06),
      z: [Math.max(0, Math.min(...zz) - 3), Math.max(...zz) + 3] };
  }
  // world (GB, GB, score) -> unit cube [-0.5, 0.5]^3
  function unit(r, s, v, z) {
    return [(Math.log10(s) - r.x[0]) / (r.x[1] - r.x[0]) - 0.5, (Math.log10(v) - r.y[0]) / (r.y[1] - r.y[0]) - 0.5,
      (z - r.z[0]) / (r.z[1] - r.z[0]) - 0.5];
  }
  function projector(W, H) {
    const cy = Math.cos(st.yaw), sy = Math.sin(st.yaw), cp = Math.cos(st.pitch), sp = Math.sin(st.pitch);
    const scale = Math.min(W * 0.58, H * 0.92) * st.zoom, D = 3.2;
    return ([x, y, z]) => {
      const x1 = x * cy - y * sy, y1 = x * sy + y * cy;
      const up = z * cp - y1 * sp, depth = z * sp + y1 * cp;
      const f = D / (D + depth);
      return [W / 2 + x1 * f * scale, H * 0.44 - up * f * scale, depth];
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
    const r = ranges(d), P = projector(W, H), U = (s, v, z) => P(unit(r, s, v, z));
    const ink = cssVar("--text-secondary"), border = cssVar("--border");
    g.font = "10.5px system-ui, sans-serif"; g.lineWidth = 1;

    // Floor grid (log ticks) and score ticks on the back edge.
    const ticks = [0.3, 1, 3, 10, 30, 100, 300, 1000, 3000];
    const inX = ticks.filter((t) => Math.log10(t) > r.x[0] && Math.log10(t) < r.x[1]);
    const inY = ticks.filter((t) => Math.log10(t) > r.y[0] && Math.log10(t) < r.y[1]);
    const sx = (u) => 10 ** (r.x[0] + (u + 0.5) * (r.x[1] - r.x[0])), sv = (u) => 10 ** (r.y[0] + (u + 0.5) * (r.y[1] - r.y[0]));
    const z0 = r.z[0], z1 = r.z[1];
    const line = (a, b, col, dash) => { g.strokeStyle = col; g.setLineDash(dash || []); g.beginPath(); g.moveTo(a[0], a[1]); g.lineTo(b[0], b[1]); g.stroke(); g.setLineDash([]); };
    for (const t of inX) { line(U(t, sv(-0.5), z0), U(t, sv(0.5), z0), border); const q = U(t, sv(-0.5), z0); g.fillStyle = ink; g.textAlign = "center"; g.fillText(gb(t), q[0], q[1] + 13); }
    for (const t of inY) { line(U(sx(-0.5), t, z0), U(sx(0.5), t, z0), border); const q = U(sx(0.5), t, z0); g.fillStyle = ink; g.textAlign = "left"; g.fillText(gb(t), q[0] + 5, q[1] + 4); }
    const step = z1 - z0 > 30 ? 10 : 5;
    for (let z = Math.ceil(z0 / step) * step; z <= z1; z += step) {
      line(U(sx(-0.5), sv(0.5), z), U(sx(0.5), sv(0.5), z), border, [2, 3]);
      const q = U(sx(-0.5), sv(0.5), z); g.fillStyle = ink; g.textAlign = "right"; g.fillText(String(z), q[0] - 5, q[1] + 3);
    }
    const lab = (p, text, align) => { g.fillStyle = ink; g.textAlign = align; g.fillText(text, p[0], p[1]); };
    lab(U(sx(0), sv(-0.5), z0).map((v, i) => v + (i === 1 ? 34 : 0)), "Storage (GB, log)", "center");
    lab(U(sx(0.5), sv(0), z0).map((v, i) => v + (i === 0 ? 30 : 18)), "VRAM est. (GB, log)", "left");
    lab(U(sx(-0.5), sv(0.5), z1).map((v, i) => v + (i === 1 ? -8 : 0)), d.metric_label || "Score", "center");

    // Frontier surface: staircase cells (tops + risers), back to front, translucent.
    const s = d.surface, polys = [];
    if (s && s.xs.length) {
      const X = [...s.xs, sx(0.5)], Y = [...s.ys, sv(0.5)];
      for (let i = 0; i < s.xs.length; i++) for (let j = 0; j < s.ys.length; j++) {
        const z = s.z[i][j];
        if (z == null) continue;
        polys.push([U(X[i], Y[j], z), U(X[i + 1], Y[j], z), U(X[i + 1], Y[j + 1], z), U(X[i], Y[j + 1], z)]);
        const zn = i + 1 < s.xs.length ? s.z[i + 1][j] : null, zm = j + 1 < s.ys.length ? s.z[i][j + 1] : null;
        if (zn != null && zn !== z) polys.push([U(X[i + 1], Y[j], z), U(X[i + 1], Y[j + 1], z), U(X[i + 1], Y[j + 1], zn), U(X[i + 1], Y[j], zn)]);
        if (zm != null && zm !== z) polys.push([U(X[i], Y[j + 1], z), U(X[i + 1], Y[j + 1], z), U(X[i + 1], Y[j + 1], zm), U(X[i], Y[j + 1], zm)]);
      }
    }
    const fill = cssVar("--series-1");
    polys.sort((a, b) => b.reduce((t, p) => t + p[2], 0) - a.reduce((t, p) => t + p[2], 0));
    for (const poly of polys) {
      g.beginPath(); g.moveTo(poly[0][0], poly[0][1]); for (const p of poly.slice(1)) g.lineTo(p[0], p[1]); g.closePath();
      g.globalAlpha = st.highlight ? 0.12 : 0.22; g.fillStyle = fill; g.fill();
      g.globalAlpha = st.highlight ? 0.1 : 0.2; g.strokeStyle = fill; g.stroke(); g.globalAlpha = 1;
    }

    // Points, far to near, with drop lines to the floor.
    const hl = st.highlight, ids = hl ? new Set([hl.remove.id, hl.keep.id]) : null;
    const pts = d.points.map((p) => ({ p, s: U(p.storage_gb, p.vram_gb, p.score), f: U(p.storage_gb, p.vram_gb, z0) }))
      .sort((a, b) => b.s[2] - a.s[2]);
    st.screen = pts;
    const boxes = [];
    const freeLabel = (x, y, text) => { // skip labels that would overlap another label
      const w = text.length * 6.2, b = [x, y - 10, x + w, y + 2];
      if (boxes.some((o) => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1])) return false;
      boxes.push(b); return true;
    };
    for (const { p, s: q, f } of pts) {
      const dim = ids && !ids.has(p.id);
      g.globalAlpha = dim ? 0.25 : 1;
      line(q, f, border, [2, 2]);
      const col = p.kind === "candidate" ? cssVar("--series-2") : p.kind === "reference" ? cssVar("--muted") : fill;
      g.lineWidth = 2; g.beginPath();
      if (p.kind === "candidate") { g.moveTo(q[0], q[1] - 6); g.lineTo(q[0] + 6, q[1]); g.lineTo(q[0], q[1] + 6); g.lineTo(q[0] - 6, q[1]); g.closePath(); }
      else g.arc(q[0], q[1], p.kind === "reference" ? 3.5 : 5, 0, 6.3);
      if (p.inside_shell) { g.fillStyle = cssVar("--surface-1"); g.fill(); g.strokeStyle = cssVar("--muted"); g.stroke(); }
      else { g.fillStyle = col; g.fill(); g.strokeStyle = cssVar("--surface-1"); g.stroke(); }
      g.lineWidth = 1;
      if (((p.on_shell && !hl) || (ids && ids.has(p.id))) && freeLabel(q[0] + 8, q[1] - 6, p.name)) {
        g.fillStyle = cssVar("--text-primary"); g.textAlign = "left"; g.fillText(p.name, q[0] + 8, q[1] - 6);
      }
      g.globalAlpha = 1;
    }
    if (hl) {
      const a = pts.find((x) => x.p.id === hl.remove.id), b = pts.find((x) => x.p.id === hl.keep.id);
      const ring = (x, col, text) => { if (!x) return; g.lineWidth = 2.5; g.strokeStyle = col; g.beginPath(); g.arc(x.s[0], x.s[1], 11, 0, 6.3); g.stroke();
        g.fillStyle = col; g.font = "600 11px system-ui"; g.textAlign = "left"; g.fillText(text, x.s[0] + 14, x.s[1] + 14); g.font = "10.5px system-ui"; g.lineWidth = 1; };
      if (a && b) line(a.s, b.s, cssVar("--text-secondary"), [5, 4]);
      ring(a, cssVar("--critical"), "inside the shell: delete after replacement");
      ring(b, cssVar("--good"), "replacement");
    }
    if (st.hover) {
      const p = st.hover.p;
      st.tip.innerHTML = `<b>${esc(p.name)}</b><br>Score: ${p.score}<br>Storage: ${gb(p.storage_gb)}<br>VRAM (est.): ${gb(p.vram_gb)}<br>` +
        (p.kind === "candidate" ? "Candidate (not archived)" : p.kind === "reference" ? "Reference only" : p.on_shell ? "On the frontier surface" : "Inside the shell");
      st.tip.style.display = "block";
      st.tip.style.left = Math.min(st.hover.s[0] + 12, W - 210) + "px"; st.tip.style.top = Math.max(0, st.hover.s[1] - 10) + "px";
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

  function attach(canvas, tip) {
    st.canvas = canvas; st.tip = tip;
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
      if (best !== st.hover) { st.hover = best; draw(); }
    });
    const end = () => { st.drag = null; };
    canvas.addEventListener("pointerup", end); canvas.addEventListener("pointercancel", end);
    canvas.addEventListener("pointerleave", () => { if (st.hover) { st.hover = null; draw(); } });
    canvas.addEventListener("wheel", (e) => { e.preventDefault(); st.zoom = Math.max(0.5, Math.min(3, st.zoom * (e.deltaY < 0 ? 1.1 : 0.9))); draw(); }, { passive: false });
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
  function highlight(p) {
    st.highlight = p;
    if (p && !reduced.matches && st.pitch < 0.2) setView("3d"); else draw();
  }
  return { attach, setData, setView, highlight, redraw: draw };
})();
