"use strict";
// Study 655, revision 51eddde. Both endpoint maxima occur at 128 IDs.
// Sharing >= 50% makes disjoint individual-error switches feasible.
function classifyLoss(lo, hi, tolerance) {
  if (lo > tolerance) return "Show stability";
  return hi <= tolerance ? "Keep single display" : "Uncertain";
}

function lossRows(study, sharing, layout) {
  const p = 1 - sharing;
  const {bounds, singleAxis} = study.layouts[layout];
  return [["Synchronized", p], ["Independent", p*p], ["Disjoint", 0]].map(([name,t]) => {
    const [lo,hi] = bounds.map(a => t*a + 2*(p-t)*singleAxis);
    return {name, lo, hi, decision: classifyLoss(lo, hi, study.tolerance)};
  });
}

function renderStability(study) {
  const q = Number(document.querySelector("#sharing").value);
  document.querySelector("#share-value").textContent = q + "%";
  const rows = lossRows(study, q/100, document.querySelector("#layout").value);
  const pct = v => (100*v).toFixed(3) + "%";
  document.querySelector("#loss-results").innerHTML = rows.map(({name,lo,hi,decision}) =>
    `<div class="loss-row"><span>${name}</span><span class="loss-bar"><i style="width:${200*hi}%"></i></span>
      <span>${lo === hi ? pct(hi) : pct(lo)+" – "+pct(hi)}</span><b>${decision}</b></div>`
  ).join("") + '<p class="sub">Bars show upper bounds on a 0–50% scale. The vertical line marks 10%.</p>';
}
if (typeof document !== "undefined") {
  const {study} = JSON.parse(document.querySelector("#initial").textContent);
  const update = () => renderStability(study);
  document.querySelector("#sharing").addEventListener("input", update);
  document.querySelector("#layout").addEventListener("change", update);
  update();
} else {
  module.exports = {lossRows, classifyLoss};
}
