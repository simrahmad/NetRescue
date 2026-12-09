// Pure helpers of the dashboard (no DOM, no network), so they can be tested with `node --test`.
// Loaded in the browser as a plain script (window.NR) and with require() in the tests.
(function (root, factory) {
  if (typeof module === "object" && module.exports) module.exports = factory();
  else root.NR = factory();
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  const FLOW_COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9"];
  const UTIL_AMBER = 0.5, UTIL_RED = 0.8;     // below 50 % green, 50-80 % amber, from 80 % red (same 0.8 as the monitor)
  const COLORS = { up: "#2e9e5b", amber: "#e0a21b", red: "#d24141", down: "#8a949a", unknown: "#b8c0c4" };

  const isNum = (v) => typeof v === "number" && Number.isFinite(v);
  const num = (v, d = 1) => (isNum(v) ? v.toFixed(d) : "n/a");

  // Scale the node positions of the topology file into a width x height box (aspect ratio kept, centred).
  // Nodes without `pos` are put on a circle, so any topology draws something.
  function layoutNodes(nodes, width, height, pad) {
    pad = pad === undefined ? 50 : pad;
    const out = {};
    const placed = nodes.filter((n) => Array.isArray(n.pos) && n.pos.length === 2 && n.type !== "host");
    const rest = nodes.filter((n) => n.type !== "host" && !(Array.isArray(n.pos) && n.pos.length === 2));
    if (placed.length) {
      const xs = placed.map((n) => n.pos[0]), ys = placed.map((n) => n.pos[1]);
      const minX = Math.min(...xs), maxX = Math.max(...xs), minY = Math.min(...ys), maxY = Math.max(...ys);
      const sx = (width - 2 * pad) / Math.max(1, maxX - minX), sy = (height - 2 * pad) / Math.max(1, maxY - minY);
      const k = Math.min(sx, sy);
      const ox = (width - k * (maxX - minX)) / 2, oy = (height - k * (maxY - minY)) / 2;
      for (const n of placed) out[n.id] = [ox + k * (n.pos[0] - minX), oy + k * (n.pos[1] - minY)];
    }
    rest.forEach((n, i) => {
      const a = (2 * Math.PI * i) / Math.max(1, rest.length);
      out[n.id] = [width / 2 + (width / 2 - pad) * 0.6 * Math.cos(a), height / 2 + (height / 2 - pad) * 0.6 * Math.sin(a)];
    });
    // a host sits beside its switch, on the side facing away from the centre of the map
    for (const n of nodes.filter((n) => n.type === "host")) {
      const s = out[n.switch];
      if (!s) continue;
      const dx = s[0] - width / 2, dy = s[1] - height / 2, len = Math.hypot(dx, dy) || 1;
      out[n.id] = [s[0] + (dx / len) * 34, s[1] + (dy / len) * 34];
    }
    return out;
  }

  // green / amber / red by utilization; grey when the link is down; neutral when unknown
  function linkColor(link) {
    if (!link) return COLORS.unknown;
    if (link.status === "down") return COLORS.down;
    if (!isNum(link.util)) return COLORS.unknown;
    return link.util >= UTIL_RED ? COLORS.red : link.util >= UTIL_AMBER ? COLORS.amber : COLORS.up;
  }

  // line width grows with the capacity of the link: 3 px for the smallest, 9 px for the largest
  function linkWidth(capacity, maxCapacity) {
    if (!isNum(capacity) || !isNum(maxCapacity) || maxCapacity <= 0) return 3;
    return 3 + 6 * Math.min(1, capacity / maxCapacity);
  }

  const flowColor = (index) => FLOW_COLORS[((index % FLOW_COLORS.length) + FLOW_COLORS.length) % FLOW_COLORS.length];

  function linkId(a, b) {
    const n = (s) => parseInt(String(s).replace(/\D/g, ""), 10);
    return n(a) <= n(b) ? `${a}-${b}` : `${b}-${a}`;
  }

  // Parallel offsets so flows that share a link are drawn side by side instead of on top of each other.
  // routes: [{flow, switches}] -> {flow: [offset in px for each segment]} (segments of the switch path)
  function overlayOffsets(routes, spacing) {
    spacing = spacing === undefined ? 5 : spacing;
    const users = {};
    for (const r of routes) {
      const sw = r.switches || [];
      for (let i = 0; i < sw.length - 1; i++) (users[linkId(sw[i], sw[i + 1])] ||= []).push(r.flow);
    }
    const out = {};
    for (const r of routes) {
      const sw = r.switches || [];
      out[r.flow] = [];
      for (let i = 0; i < sw.length - 1; i++) {
        const list = users[linkId(sw[i], sw[i + 1])];
        out[r.flow].push((list.indexOf(r.flow) - (list.length - 1) / 2) * spacing);
      }
    }
    return out;
  }

  // Flows whose switch path differs from the previous poll (and the very first poll is not a change)
  function changedFlows(previous, routes) {
    if (!previous) return [];
    const before = {};
    for (const r of previous) before[r.flow] = (r.switches || []).join(">");
    return routes.filter((r) => r.flow in before && before[r.flow] !== (r.switches || []).join(">")).map((r) => r.flow);
  }

  // Cost panel: one bar per link of the flow's path, stacked weighted terms. Missing numbers become null (no bar).
  function costBars(route) {
    const links = (route && route.links) || [];
    const pick = (k) => links.map((l) => (isNum(l[k]) ? l[k] : null));
    return {
      labels: links.map((l) => l.link),
      latency: pick("latency_term"), loss: pick("loss_term"), util: pick("util_term"),
      router: pick("router_cost"),
      status: links.map((l) => l.status),
      total: links.reduce((s, l) => s + (isNum(l.cost) ? l.cost : 0), 0),
    };
  }

  function eventText(e) {
    const flow = e.flow ? `${e.flow}: ` : "";
    if (e.type === "route_change") {
      const from = e.from_path ? e.from_path : "start";
      return `${flow}${from} to ${e.to_path || "?"}. ${e.reason || ""}`.trim();
    }
    return `${flow}${e.reason || ""}`.trim();
  }

  // ---- comparison page ----
  // summary entries -> chart data for one metric: {labels: scenarios, datasets:[{label: router, data, low, high, n}]}
  function barData(summary, metric, scenarios, routers) {
    const find = (s, r) => summary.find((e) => e.scenario === s && e.router === r);
    return {
      labels: scenarios,
      datasets: routers.map((router) => {
        const cells = scenarios.map((s) => { const e = find(s, router); return e ? e[metric] : null; });
        const ok = (c) => c && isNum(c.mean);
        return {
          label: router,
          data: cells.map((c) => (ok(c) ? c.mean : null)),
          low: cells.map((c) => (ok(c) ? c.ci_low : null)),
          high: cells.map((c) => (ok(c) ? c.ci_high : null)),
          n: cells.map((c) => (ok(c) ? c.n : 0)),
        };
      }),
    };
  }

  const present = (summary, key, order) => {
    const have = new Set(summary.map((e) => e[key]));
    return order.filter((x) => have.has(x)).concat([...have].filter((x) => !order.includes(x)).sort());
  };

  return { COLORS, FLOW_COLORS, isNum, num, layoutNodes, linkColor, linkWidth, flowColor, linkId,
           overlayOffsets, changedFlows, costBars, eventText, barData, present };
});
