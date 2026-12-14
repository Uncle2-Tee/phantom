// Run: node --experimental-strip-types --test tests/chart.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { extent, niceTicks, linear, nearestIndex, linePath, areaPath, decimalsForTicks, timeLabel } from "../src/lib/chart.ts";

test("extent pads a moving series and gives a flat one a visible band", () => {
  const [lo, hi] = extent([100, 110]);
  assert.ok(lo < 100 && hi > 110 && Math.abs((100 - lo) - (hi - 110)) < 1e-9);
  const [a, b] = extent([1000, 1000, 1000]);
  assert.ok(a < 1000 && b > 1000);
  assert.deepEqual(extent([0, 0]), [-1, 1]);
  assert.deepEqual(extent([]), [0, 1]);
});

test("niceTicks are round numbers inside the domain", () => {
  const t = niceTicks(987, 1043, 3);
  assert.ok(t.length >= 2 && t.every((v) => v >= 987 && v <= 1043));
  assert.ok(t.every((v) => v % 10 === 0 || v % 20 === 0 || v % 25 === 0 || v % 5 === 0));
  assert.deepEqual(niceTicks(0, 100, 4), [0, 50, 100]);
  assert.deepEqual(niceTicks(5, 5, 3), []);
  const small = niceTicks(1.0801, 1.0809, 3);                       // narrow range: must still get 2+ gridlines
  assert.ok(small.length >= 2 && small.every((v) => v >= 1.0801 && v <= 1.0809));
  assert.ok(niceTicks(1000.1, 1000.4, 3).length >= 2);
});

test("linear maps domain to range, including an inverted y axis", () => {
  const y = linear(0, 100, 200, 0);
  assert.equal(y(0), 200); assert.equal(y(100), 0); assert.equal(y(50), 100);
  assert.equal(linear(5, 5, 0, 10)(5), 5); // degenerate domain does not divide by zero
});

test("nearestIndex finds the closest point from either side", () => {
  const xs = [0, 10, 20, 100];
  assert.equal(nearestIndex(xs, -50), 0);
  assert.equal(nearestIndex(xs, 4), 0);
  assert.equal(nearestIndex(xs, 6), 1);
  assert.equal(nearestIndex(xs, 59), 2);
  assert.equal(nearestIndex(xs, 61), 3);
  assert.equal(nearestIndex(xs, 9999), 3);
  assert.equal(nearestIndex([], 5), -1);
  assert.equal(nearestIndex([7], 5), 0);
});

test("paths are well formed", () => {
  const pts = [{ x: 0, y: 10 }, { x: 5, y: 4 }, { x: 10, y: 6 }];
  assert.equal(linePath(pts), "M0.0 10.0 L5.0 4.0 L10.0 6.0");
  assert.ok(areaPath(pts, 20).endsWith("L10.0 20 L0.0 20 Z"));
  assert.equal(areaPath([], 20), "");
});

test("axis decimals show every tick exactly", () => {
  assert.equal(decimalsForTicks([1000, 1020, 1040]), 0);
  assert.equal(decimalsForTicks([0.5, 1, 1.5]), 1);
  assert.equal(decimalsForTicks([1.08025, 1.0805]), 5);
  assert.equal(decimalsForTicks([]), 0);
});

test("time labels differ by range", () => {
  const ms = Date.UTC(2026, 10, 4, 14, 5);
  assert.notEqual(timeLabel("1d", ms), timeLabel("30d", ms));
  assert.ok(timeLabel("all", ms).includes("2026"));
  assert.ok(timeLabel("30d", ms, true).length > timeLabel("30d", ms).length);
});
