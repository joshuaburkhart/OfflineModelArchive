"use strict";
const assert = require("node:assert/strict");
const {lossRows, classifyLoss} = require("../src/offline_model_archive/dashboard/static/stability.js");
const study = require("../src/offline_model_archive/dashboard/static/study655.json");

assert.equal(study.version, 1);
assert.equal(study.tolerance, .1);
assert.deepEqual(study.sizes, [8, 32, 128]);
assert.equal(classifyLoss(.09, .10, .1), "Keep single display");
assert.equal(classifyLoss(.10, .11, .1), "Uncertain");
assert.equal(classifyLoss(.100001, .11, .1), "Show stability");

// Independent integer reference in millionths, using the rounded job table
// widened by one unit on each side per the study 655 protocol.
for (const [layout, lower, upper, b] of [
  ["all", 440804, 458462, 380], ["one", 253577, 271234, 128],
]) {
  for (let percent = 50; percent <= 100; percent++) {
    const n = 100 - percent;
    const rows = lossRows(study, percent / 100, layout);
    assert.deepEqual(rows.map(r => r.name), ["Synchronized", "Independent", "Disjoint"]);
    [100*n, n*n, 0].forEach((both, i) => {
      const expected = a => (both*a*1024 + 2*(100*n-both)*b*1e6) / (1024*1e10);
      const lo = expected(lower-1), hi = expected(upper+1);
      assert.ok(Math.abs(rows[i].lo-lo) < 1e-14 && Math.abs(rows[i].hi-hi) < 1e-14);
      assert.equal(rows[i].decision, hi <= .1 ? "Keep single display" : lo > .1 ? "Show stability" : "Uncertain");
    });
  }
}
console.log("306 study intervals and decisions passed");
