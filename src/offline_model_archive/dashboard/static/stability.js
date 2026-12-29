"use strict";
// Study 655, revision 51eddde. Both endpoint maxima occur at 128 IDs.
// Sharing >= 50% makes disjoint individual-error switches feasible.
function lossRows(sharing, singleton) {
  const p = 1 - sharing;
  const b = singleton ? 1/8 : (3*128-4)/(8*128);
  const bounds = singleton ? [0.253576, 0.271235] : [0.440803, 0.458463];
  return [["Synchronized", p], ["Independent", p*p], ["Disjoint", 0]].map(([name,t]) => {
    const [lo,hi] = bounds.map(a => t*a + 2*(p-t)*b);
    const decision = lo > .10 ? "Show stability" : hi <= .10 ? "Keep single display" : "Uncertain";
    return {name, lo, hi, decision};
  });
}
function renderStability() {
  const q = Number(document.querySelector("#sharing").value);
  document.querySelector("#share-value").textContent = q + "%";
  const rows = lossRows(q/100, document.querySelector("#layout").value === "one");
  const pct = v => (100*v).toFixed(3) + "%";
  document.querySelector("#loss-results").innerHTML = rows.map(({name,lo,hi,decision}) =>
    `<div class="loss-row"><span>${name}</span><span class="loss-bar"><i style="width:${200*hi}%"></i></span>
      <span>${lo === hi ? pct(hi) : pct(lo)+" – "+pct(hi)}</span><b>${decision}</b></div>`
  ).join("") + '<p class="sub">Bars show upper bounds on a 0–50% scale. The vertical line marks 10%.</p>';
}
if (typeof document !== "undefined") {
  document.querySelector("#sharing").addEventListener("input", renderStability);
  document.querySelector("#layout").addEventListener("change", renderStability);
  renderStability();
}
