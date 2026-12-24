"use strict";

// Behavioral regression for Hunt time synchronization and plot-area alignment.
// This reads the real viewer source but uses only fake charts and a fake
// checkbox: no browser, DB, CSV, network or ebusd access is needed.
const assert = require("assert");
const fs = require("fs");
const path = require("path");
const vm = require("vm");

const htmlPath = process.env.HUNT_VIEWER_HTML || path.join(__dirname, "viewer", "index.html");
const html = fs.readFileSync(htmlPath, "utf8");

function section(startMarker, endMarker) {
  const start = html.indexOf(startMarker);
  const end = html.indexOf(endMarker, start < 0 ? 0 : start + startMarker.length);
  if (start < 0 || end < 0) {
    throw new Error("Unable to extract " + startMarker + " from " + htmlPath);
  }
  return html.slice(start, end);
}

// Extract the actual navigation functions, not a duplicate implementation.
const source = [
  section("function huntTimeSyncIsEnabled()", "function timeSyncActive("),
  section("function timeSyncActive(", "function setTimeChartRange("),
  section("function setTimeChartRange(", "function applyTimeChartRange("),
  section("function applyTimeChartRange(", "function zoomTimeChart("),
  section("function zoomTimeChart(", "function resetTimeZoom("),
].join("\n");
const alignmentSource = section(
  "function huntYAxisFit(", "function huntFullTimeRange(");

const checkbox = { checked: true };
const context = {
  console,
  document: {
    getElementById: id => id === "huntSyncGraphs" ? checkbox : null,
  },
};
vm.createContext(context);
vm.runInContext(
  "var huntTimeSyncEnabled = false;\n" +
  "var huntTimeSyncRange = null;\n" +
  "var huntYAxisWidth = 0;\n" +
  "var huntCharts = [];",
  context
);
vm.runInContext(alignmentSource, context);
vm.runInContext(source, context);

function makeChart(inHunt, naturalYWidth = 40) {
  return {
    naturalYWidth,
    options: { scales: { x: {}, y: inHunt ? { afterFit: context.huntYAxisFit } : {} } },
    scales: { x: { min: 0, max: 1000 }, y: { width: naturalYWidth } },
    chartArea: { left: naturalYWidth, right: 500 },
    canvas: {
      closest: selector => inHunt && selector === "#huntCharts" ? {} : null,
    },
    update() {
      // Fake Chart.js fit(): recover the natural width, then run afterFit().
      this.scales.y.width = this.naturalYWidth;
      if (this.options.scales.y.afterFit) {
        this.options.scales.y.afterFit(this.scales.y);
      }
      this.chartArea.left = this.scales.y.width;
      this.scales.x.min = this.options.scales.x.min;
      this.scales.x.max = this.options.scales.x.max;
    },
  };
}

function assertRange(chart, min, max) {
  assert.strictEqual(chart.options.scales.x.min, min);
  assert.strictEqual(chart.options.scales.x.max, max);
  assert.strictEqual(chart.scales.x.min, min);
  assert.strictEqual(chart.scales.x.max, max);
}

const a = makeChart(true, 40);
const b = makeChart(true, 140);
context.a = a;
context.b = b;
vm.runInContext("huntCharts = [a, b];", context);

// Numeric and enum axes can have different natural widths. The widest one
// aligns every plot start without truncating any label.
context.huntAlignChartAreas();
assert.strictEqual(a.scales.y.width, 140);
assert.strictEqual(b.scales.y.width, 140);
assert.strictEqual(a.chartArea.left, b.chartArea.left);

// A longer enum label is measured again instead of leaving a stale width.
b.naturalYWidth = 180;
context.huntAlignChartAreas();
assert.strictEqual(a.scales.y.width, 180);
assert.strictEqual(b.scales.y.width, 180);
assert.strictEqual(a.chartArea.left, b.chartArea.left);

// The internal boolean is deliberately false while the visible box is checked.
// Array membership must still propagate the range to both charts.
context.applyTimeChartRange(a, { min: 0, max: 10000 });
assertRange(a, 0, 10000);
assertRange(b, 0, 10000);
assert.strictEqual(vm.runInContext("huntTimeSyncRange.min", context), 0);

// Wheel zoom uses the same propagation path and updates every scale.
context.zoomTimeChart(a, 0.5, 0.5);
assertRange(a, 2500, 7500);
assertRange(b, 2500, 7500);

// Pan supplies an absolute range through the same function.
context.applyTimeChartRange(a, { min: 3000, max: 8000 });
assertRange(a, 3000, 8000);
assertRange(b, 3000, 8000);

// A rebuilt chart outside the internal array is found through #huntCharts and
// is included as the triggering target as well as the other charts.
const rebuilt = makeChart(true, 75);
context.rebuilt = rebuilt;
context.applyTimeChartRange(rebuilt, { min: 4000, max: 9000 });
assertRange(rebuilt, 4000, 9000);
assertRange(a, 4000, 9000);
assertRange(b, 4000, 9000);

// The main chart is outside #huntCharts and remains independent.
const main = makeChart(false, 60);
context.applyTimeChartRange(main, { min: 10, max: 20 });
assertRange(main, 10, 20);
assertRange(a, 4000, 9000);
assertRange(b, 4000, 9000);

// Unchecking the visible box restores independent navigation immediately.
checkbox.checked = false;
context.applyTimeChartRange(a, { min: 22, max: 33 });
assertRange(a, 22, 33);
assertRange(b, 4000, 9000);

// Rebuilt Hunt charts inherit the shared width; the independent main chart
// keeps its own natural axis and never joins the Hunt alignment group.
assert.strictEqual(a.scales.y.width, 180);
assert.strictEqual(b.scales.y.width, 180);
assert.strictEqual(rebuilt.scales.y.width, 180);
assert.strictEqual(main.scales.y.width, 60);

console.log("Hunt time-sync behavioral tests: OK");
