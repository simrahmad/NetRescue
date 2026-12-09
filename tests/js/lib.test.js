// node --test tests/js   (run by tests/test_dashboard_js.py)
const test = require("node:test");
const assert = require("node:assert");
const NR = require("../../dashboard/static/lib.js");

const nodes = [
  { id: "s1", type: "switch", pos: [80, 60] }, { id: "s2", type: "switch", pos: [900, 430] },
  { id: "s3", type: "switch", pos: [480, 250] }, { id: "h1", type: "host", switch: "s1" },
];

test("layout keeps every node inside the box and keeps the aspect ratio", () => {
  const p = NR.layoutNodes(nodes, 1000, 520, 60);
  for (const id of ["s1", "s2", "s3"]) {
    assert.ok(p[id][0] >= 60 - 1e-9 && p[id][0] <= 940 + 1e-9, id);
    assert.ok(p[id][1] >= 60 - 1e-9 && p[id][1] <= 460 + 1e-9, id);
  }
  const k1 = (p.s2[0] - p.s1[0]) / 820, k2 = (p.s2[1] - p.s1[1]) / 370;
  assert.ok(Math.abs(k1 - k2) < 1e-9);
  assert.ok(p.h1, "host placed beside its switch");
});

test("layout without positions falls back to a circle", () => {
  const p = NR.layoutNodes([{ id: "a", type: "switch" }, { id: "b", type: "switch" }, { id: "c", type: "switch" }], 1000, 500);
  assert.strictEqual(Object.keys(p).length, 3);
  assert.notDeepStrictEqual(p.a, p.b);
});

test("link colour: green, amber, red, grey for down, neutral when unknown", () => {
  assert.strictEqual(NR.linkColor({ status: "up", util: 0.1 }), NR.COLORS.up);
  assert.strictEqual(NR.linkColor({ status: "up", util: 0.5 }), NR.COLORS.amber);
  assert.strictEqual(NR.linkColor({ status: "congested", util: 0.8 }), NR.COLORS.red);
  assert.strictEqual(NR.linkColor({ status: "down", util: 0.9 }), NR.COLORS.down);
  assert.strictEqual(NR.linkColor({ status: "up", util: null }), NR.COLORS.unknown);
  assert.strictEqual(NR.linkColor(undefined), NR.COLORS.unknown);
});

test("link width grows with capacity and survives bad input", () => {
  assert.ok(NR.linkWidth(20, 20) > NR.linkWidth(10, 20));
  assert.strictEqual(NR.linkWidth(20, 20), 9);
  assert.strictEqual(NR.linkWidth(undefined, 20), 3);
  assert.strictEqual(NR.linkWidth(5, 0), 3);
});

test("linkId orders switches numerically", () => {
  assert.strictEqual(NR.linkId("s10", "s2"), "s2-s10");
  assert.strictEqual(NR.linkId("s4", "s5"), "s4-s5");
});

test("flows that share a link are drawn side by side", () => {
  const o = NR.overlayOffsets([{ flow: "F1", switches: ["s1", "s4", "s5"] }, { flow: "F3", switches: ["s2", "s4", "s5"] }], 6);
  assert.strictEqual(o.F1[0], 0);                      // s1-s4 is used by F1 only
  assert.deepStrictEqual([o.F1[1], o.F3[1]], [-3, 3]); // s4-s5 is shared
});

test("route change detection ignores the first poll and unchanged paths", () => {
  const a = [{ flow: "F1", switches: ["s1", "s2"] }, { flow: "F2", switches: ["s3", "s4"] }];
  const b = [{ flow: "F1", switches: ["s1", "s4", "s2"] }, { flow: "F2", switches: ["s3", "s4"] }];
  assert.deepStrictEqual(NR.changedFlows(null, a), []);
  assert.deepStrictEqual(NR.changedFlows(a, a), []);
  assert.deepStrictEqual(NR.changedFlows(a, b), ["F1"]);
});

test("cost bars tolerate missing numbers", () => {
  const r = { links: [{ link: "s1-s2", latency_term: 0.1, loss_term: 0, util_term: 0.02, cost: 0.12, router_cost: 0.12, status: "up" },
                       { link: "s2-s3", latency_term: null, loss_term: null, util_term: null, cost: null, status: "unmeasured" }] };
  const b = NR.costBars(r);
  assert.deepStrictEqual(b.labels, ["s1-s2", "s2-s3"]);
  assert.deepStrictEqual(b.latency, [0.1, null]);
  assert.ok(Math.abs(b.total - 0.12) < 1e-12);
  assert.deepStrictEqual(NR.costBars(undefined).labels, []);
});

test("event text", () => {
  assert.match(NR.eventText({ type: "route_change", flow: "F1", from_path: null, to_path: "s1-s2", reason: "initial" }), /^F1: start to s1-s2\./);
  assert.strictEqual(NR.eventText({ type: "link_down", flow: "F2", reason: "link s4-s5 went down" }), "F2: link s4-s5 went down");
  assert.strictEqual(NR.eventText({ type: "congestion" }), "");
});

test("num formats or says n/a", () => {
  assert.strictEqual(NR.num(3.14159, 2), "3.14");
  assert.strictEqual(NR.num(null), "n/a");
  assert.strictEqual(NR.num(NaN), "n/a");
});

const summary = [
  { scenario: "delay", router: "adaptive", recovery_time_s: { mean: 5, ci_low: 4, ci_high: 6, n: 5 } },
  { scenario: "delay", router: "hopcount", recovery_time_s: { mean: null, ci_low: null, ci_high: null, n: 0 } },
  { scenario: "loss", router: "adaptive", recovery_time_s: { mean: 7, ci_low: 7, ci_high: 7, n: 1 } },
];

test("barData aligns scenarios x routers and leaves gaps as null", () => {
  const d = NR.barData(summary, "recovery_time_s", ["delay", "loss"], ["hopcount", "adaptive"]);
  assert.deepStrictEqual(d.labels, ["delay", "loss"]);
  assert.deepStrictEqual(d.datasets[0].data, [null, null]);
  assert.deepStrictEqual(d.datasets[1].data, [5, 7]);
  assert.deepStrictEqual(d.datasets[1].low, [4, 7]);
  assert.deepStrictEqual(d.datasets[1].n, [5, 1]);
});

test("present keeps the preferred order and appends unknown names", () => {
  assert.deepStrictEqual(NR.present([{ router: "adaptive" }, { router: "zzz" }, { router: "hopcount" }], "router", ["hopcount", "ospf_static", "adaptive"]), ["hopcount", "adaptive", "zzz"]);
});
