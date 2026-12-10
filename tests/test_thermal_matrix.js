"use strict";

const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

global.window = global;
require(path.join(__dirname, "../dashboard/static/js/thermal_matrix.js"));

const health = (state = "HEALTHY", reason = "") => ({ state, reason });
const points = Array.from({ length: 6 }, (_, index) => ({
  id: index + 1,
  received_ts: 1_800_000_000 + index * 15,
  received_at: new Date((1_800_000_000 + index * 15) * 1000).toISOString(),
  source: "simulated",
  temperature: {
    upper: index === 5 ? 26 : 20 + index,
    middle: 21 + index,
    lower: index === 4 ? null : 22 + index,
  },
  sensor_health: {
    upper: index === 2 ? health("SUSPICIOUS", "Independent verification required.") : health(),
    middle: index === 3 ? health("FAILED", "Sensor disconnected.") : health(),
    lower: health(),
  },
}));

points.push({
  received_ts: null,
  received_at: "not-a-timestamp",
  source: "simulated",
  temperature: { upper: 99, middle: 99, lower: 99 },
});

const prepared = global.GrainSafeThermalMatrix.prepareData(points, "temperature");
assert.equal(prepared.timestamps.length, 6, "invalid timestamps are excluded, not fabricated");
assert.equal(prepared.data.length, 18, "each stored timestamp has three physical layer cells");
const reversed = global.GrainSafeThermalMatrix.prepareData(points.slice().reverse(), "temperature");
const upperTimes = reversed.data.filter((point) => point.layerKey === "upper").map((point) => point.x);
assert.deepEqual(upperTimes, upperTimes.slice().sort((a, b) => a - b), "chart cells sort by actual timestamp");

const upperSuspicious = prepared.data.find((point) => point.layerKey === "upper" && point.readingId === 3);
assert.equal(upperSuspicious.healthState, "SUSPICIOUS");
assert.equal(upperSuspicious.temperature, 22, "suspicious values remain visible");
assert.equal(upperSuspicious.healthReason, "Independent verification required.");

const middleFailed = prepared.data.find((point) => point.layerKey === "middle" && point.readingId === 4);
assert.equal(middleFailed.healthState, "FAILED");
assert.equal(middleFailed.unavailable, true, "failed cells are marked unavailable");

const lowerMissing = prepared.data.find((point) => point.layerKey === "lower" && point.readingId === 5);
assert.equal(lowerMissing.temperature, null, "missing temperature remains null");
assert.equal(lowerMissing.unavailable, true);

const anomaly = global.GrainSafeThermalMatrix.prepareData(points, "deviation");
const latestUpper = anomaly.data.find((point) => point.layerKey === "upper" && point.readingId === 6);
assert.equal(latestUpper.baselineAvailable, true);
assert.equal(latestUpper.baseline, 22.8, "baseline is the mean of the first five healthy readings");
assert.ok(Math.abs(latestUpper.deviation - 3.2) < 1e-9);
assert.equal(latestUpper.anomaly, true);
assert.equal(latestUpper.source, "simulated", "source label is preserved on each cell");

const collecting = global.GrainSafeThermalMatrix.prepareData(points.slice(0, 4), "deviation");
assert.equal(collecting.data.some((point) => point.baselineAvailable), false);
const invalidReading = points.slice(0, 1);
invalidReading[0].temperature.upper = "20.0";
const invalidCell = global.GrainSafeThermalMatrix.prepareData(invalidReading, "temperature").data[0];
assert.equal(invalidCell.temperature, null, "invalid text readings are not coerced into numbers");
assert.equal(invalidCell.unavailable, true);
assert.equal(global.GrainSafeThermalMatrix.temperatureColor(10), "#456a83");
assert.equal(global.GrainSafeThermalMatrix.temperatureColor(40), "#a84333");

const context = { console, Date, setTimeout, clearTimeout, window: {} };
vm.createContext(context);
vm.runInContext(
  fs.readFileSync(path.join(__dirname, "../dashboard/static/vendor/chart.umd.min.js"), "utf8"),
  context
);
context.window.Chart = context.Chart;
vm.runInContext(
  fs.readFileSync(path.join(__dirname, "../dashboard/static/vendor/chartjs-chart-matrix.min.js"), "utf8"),
  context
);
assert.equal(context.Chart.version, "4.5.1");
assert.ok(context.Chart.registry.getController("matrix"), "matrix controller registers with Chart.js");
assert.ok(context.Chart.registry.getElement("matrix"), "matrix element registers with Chart.js");

console.log("thermal matrix checks passed");
