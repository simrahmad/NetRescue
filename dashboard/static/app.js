// NetRescue live page. Every second: ask the Flask server for the data, then redraw.
// Pure logic lives in lib.js (window.NR); this file only touches the DOM and the network.
"use strict";

const POLL_MS = 1000;
const FETCH_TIMEOUT_MS = 5000;
const SVG_NS = "http://www.w3.org/2000/svg";
const MAP_W = 1000, MAP_H = 520;
const MAX_POINTS = 30;                 // about 30 s of history in the line charts
const MAX_EVENTS = 50;
const HIGHLIGHT_MS = 4000;
const FLASH_MS = 2500;
const COST_COLORS = { latency: "#0072B2", loss: "#D55E00", util: "#E69F00" };

const state = {
  topology: null, positions: {}, maxCap: 1, flowOrder: [], routes: [], metrics: null,
  selectedFlow: null, previousRoutes: null, lastSnapshotTime: null, lastOkAt: null,
  charts: {}, events: [], eventFilter: "all", eventSignature: null,
  seenEvents: new Set(), freshEvents: new Set(), flashing: new Map(), modeBusy: false,
};

// ---------- small helpers ----------
const $ = (id) => document.getElementById(id);
const svgEl = (tag, attrs) => {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) el.setAttribute(k, v);
  return el;
};

async function getJSON(name) {
  const res = await fetch(`/api/${name}`, { signal: AbortSignal.timeout(FETCH_TIMEOUT_MS) });
  let body = null;
  try { body = await res.json(); } catch (e) { /* not JSON */ }
  if (!res.ok) throw new Error((body && body.error) || `${name} returned HTTP ${res.status}`);
  return body;
}

// ---------- main refresh ----------
async function refresh() {
  const banner = $("connection-banner");
  const names = ["topology", "metrics", "current_route", "events"];
  const results = await Promise.allSettled(names.map(getJSON));
  const data = {}, failed = [], reasons = [];
  results.forEach((r, i) => {
    if (r.status === "fulfilled") data[names[i]] = r.value;
    else { failed.push(names[i]); reasons.push(String(r.reason && r.reason.message)); }
  });

  try {
    if (data.topology && !state.topology) buildTopology(data.topology);
    if (Array.isArray(data.current_route)) acceptRoutes(data.current_route);
    else if (data.current_route && data.current_route.path) acceptRoutes([data.current_route]);   // week-1 single route
    if (data.metrics) { state.metrics = data.metrics; renderTable(data.metrics); renderCharts(data.metrics); }
    if (state.topology) drawMap();
    renderCost();
    if (Array.isArray(data.events)) renderEvents(data.events);
  } catch (err) {
    banner.textContent = `Display error: ${err.message}`;
    banner.hidden = false;
    return;
  }

  if (failed.length === 0) {
    banner.hidden = true;
    state.lastOkAt = new Date();
    $("updated").textContent = `Updated ${state.lastOkAt.toLocaleTimeString()}`;
  } else {
    const all = failed.length === names.length;
    const why = [...new Set(reasons)].slice(0, 2).join("; ").slice(0, 200);
    banner.textContent = all
      ? `No data: ${why}. ${state.lastOkAt ? "Showing the last data received. " : ""}Retrying every second.`
      : `Some data could not be loaded (${failed.join(", ")}): ${why}. Retrying every second.`;
    banner.hidden = false;
    $("updated").textContent = state.lastOkAt ? `Stale: last update ${state.lastOkAt.toLocaleTimeString()}` : "No data yet";
    if (all && !state.topology) $("topology-empty").textContent = "No data. Start the controller (or use USE_MOCK=1 / replay) and this page fills in.";
    if (all && !state.metrics) $("link-rows").innerHTML = '<tr><td colspan="6" class="empty">No data.</td></tr>';
  }
}

// ---------- routes, header, mode ----------
function acceptRoutes(routes) {
  const changed = NR.changedFlows(state.previousRoutes, routes);
  for (const f of changed) {
    state.flashing.set(f, Date.now() + FLASH_MS);
    setTimeout(() => { if ((state.flashing.get(f) || 0) <= Date.now()) { state.flashing.delete(f); if (state.topology) drawMap(); } }, FLASH_MS + 50);
  }
  state.previousRoutes = routes;
  state.routes = routes;
  const ids = routes.map((r) => r.flow);
  if (ids.join() !== state.flowOrder.join()) {
    state.flowOrder = ids;
    const sel = $("flow-select");
    sel.replaceChildren(...ids.map((id) => { const o = document.createElement("option"); o.value = id; o.textContent = id; return o; }));
    if (!ids.includes(state.selectedFlow)) state.selectedFlow = ids[0] || null;
    sel.value = state.selectedFlow || "";
    renderFlowLegend();
  }
  const mode = routes.length ? routes[0].mode : null;
  const pill = $("mode");
  pill.textContent = mode || "-";
  pill.className = "pill " + (mode || "");
  const select = $("router-select");
  if (mode && !state.modeBusy && document.activeElement !== select && [...select.options].some((o) => o.value === mode)) select.value = mode;
}

function renderFlowLegend() {
  const ul = $("flow-legend");
  ul.replaceChildren();
  state.flowOrder.forEach((id, i) => {
    const r = state.routes.find((x) => x.flow === id) || {};
    const li = document.createElement("li");
    const sw = document.createElement("span");
    sw.className = "swatch flow";
    sw.style.background = NR.flowColor(i);
    li.append(sw, `${id} ${r.src || ""} to ${r.dst || ""}`);
    ul.appendChild(li);
  });
}

async function changeRouter(name) {
  const msg = $("mode-msg");
  state.modeBusy = true;
  $("router-select").disabled = true;
  msg.textContent = `Switching to ${name}...`;
  try {
    const res = await fetch("/api/mode", { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ mode: name }), signal: AbortSignal.timeout(FETCH_TIMEOUT_MS) });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.error || `HTTP ${res.status}`);
    $("mode").textContent = body.mode;
    $("mode").className = "pill " + body.mode;
    state.previousRoutes = null;                                  // a mode set resets the controller: no flash for it
    msg.textContent = `Router set to ${body.mode}. The controller restarted its routing state.`;
  } catch (err) {
    msg.textContent = `Could not change the router: ${err.message}`;
    try { const m = await getJSON("mode"); $("router-select").value = m.mode; } catch (e) { /* keep selection */ }
  } finally {
    state.modeBusy = false;
    $("router-select").disabled = false;
    setTimeout(() => { if (!state.modeBusy) msg.textContent = ""; }, 6000);
    refresh();
  }
}

// ---------- topology map ----------
function buildTopology(topology) {
  state.topology = topology;
  state.positions = NR.layoutNodes(topology.nodes, MAP_W, MAP_H, 60);
  state.maxCap = Math.max(1, ...topology.links.filter((l) => l.routed).map((l) => l.capacity_mbps || l.bw_mbps || 0));
  $("topology-empty").hidden = true;
  $("topology").removeAttribute("hidden");
}

function drawMap() {
  const svg = $("topology"), pos = state.positions, topo = state.topology;
  const byLink = {};
  for (const l of (state.metrics && state.metrics.links) || []) byLink[l.link] = l;
  svg.replaceChildren();

  for (const l of topo.links) {                                   // host links: thin grey stubs
    if (l.routed || !pos[l.a] || !pos[l.b]) continue;
    svg.appendChild(svgEl("line", { x1: pos[l.a][0], y1: pos[l.a][1], x2: pos[l.b][0], y2: pos[l.b][1], class: "host-link" }));
  }
  for (const l of topo.links) {                                   // core links: colour = utilization, width = capacity
    if (!l.routed || !pos[l.a] || !pos[l.b]) continue;
    const m = byLink[l.id];
    const down = m && m.status === "down";
    const line = svgEl("line", { x1: pos[l.a][0], y1: pos[l.a][1], x2: pos[l.b][0], y2: pos[l.b][1], class: "link" + (down ? " down" : ""),
      stroke: NR.linkColor(m), "stroke-width": NR.linkWidth(l.capacity_mbps || l.bw_mbps, state.maxCap), "data-link": l.id });
    if (down) line.setAttribute("stroke-dasharray", "9 7");
    const title = svgEl("title");
    title.textContent = `${l.id}: ${m ? `${m.status}, util ${NR.isNum(m.util) ? Math.round(m.util * 100) + "%" : "n/a"}, latency ${NR.num(m.latency_ms)} ms, loss ${NR.num(m.loss_pct)}%` : "no data"} (${l.capacity_mbps || l.bw_mbps} Mbps)`;
    line.appendChild(title);
    svg.appendChild(line);
  }

  // flow overlays, drawn side by side where flows share a link
  const offsets = NR.overlayOffsets(state.routes, 6);
  state.routes.forEach((r, fi) => {
    const sw = r.switches || (r.path || []).filter((n) => pos[n] && n.startsWith("s"));
    const pts = [];
    for (let i = 0; i < sw.length; i++) {
      const p = pos[sw[i]];
      if (!p) continue;
      const a = pos[sw[Math.max(0, i - 1)]], b = pos[sw[Math.min(sw.length - 1, i + 1)]];
      const dx = b[0] - a[0], dy = b[1] - a[1], len = Math.hypot(dx, dy) || 1;
      const off = (offsets[r.flow] || [])[Math.min(i, (offsets[r.flow] || []).length - 1)] || 0;
      pts.push([p[0] - (dy / len) * off, p[1] + (dx / len) * off]);
    }
    if (pts.length < 2) return;
    const flashing = (state.flashing.get(r.flow) || 0) > Date.now();
    const poly = svgEl("polyline", { points: pts.map((p) => p.join(",")).join(" "), fill: "none", stroke: NR.flowColor(fi),
      "stroke-width": flashing ? 8 : 5, "stroke-linecap": "round", "stroke-linejoin": "round",
      class: "flow-path" + (flashing ? " flash" : "") + (r.flow === state.selectedFlow ? " selected" : ""), "data-flow": r.flow });
    const t = svgEl("title");
    t.textContent = `${r.flow}: ${(r.switches || []).join(" > ")}${flashing ? " (route just changed)" : ""}`;
    poly.appendChild(t);
    svg.appendChild(poly);
  });

  for (const n of topo.nodes) {                                    // nodes and city labels on top
    const p = pos[n.id];
    if (!p) continue;
    if (n.type === "host") {
      svg.appendChild(svgEl("rect", { x: p[0] - 11, y: p[1] - 11, width: 22, height: 22, rx: 4, class: "node host" }));
      const t = svgEl("text", { x: p[0], y: p[1] + 4, class: "node-label host" });
      t.textContent = n.id;
      svg.appendChild(t);
    } else {
      svg.appendChild(svgEl("circle", { cx: p[0], cy: p[1], r: 17, class: "node switch" }));
      const t = svgEl("text", { x: p[0], y: p[1] + 4.5, class: "node-label" });
      t.textContent = n.id;
      svg.appendChild(t);
      if (n.name) {
        const c = svgEl("text", { x: p[0], y: p[1] + 40, class: "city" });
        c.textContent = n.name;
        svg.appendChild(c);
      }
    }
  }
}

// ---------- link metrics table ----------
function renderTable(metrics) {
  const body = $("link-rows");
  body.replaceChildren();
  const links = metrics.links || [];
  if (!links.length) { body.innerHTML = '<tr><td colspan="6" class="empty">No link measurements yet.</td></tr>'; return; }
  for (const l of links) {
    const tr = document.createElement("tr");
    const cell = (text, cls) => { const td = document.createElement("td"); td.textContent = text; if (cls) td.className = cls; return td; };
    tr.appendChild(cell(l.link));
    const st = document.createElement("td");
    const badge = document.createElement("span");
    badge.className = `badge ${l.status}`;
    badge.textContent = l.status ?? "unknown";
    st.appendChild(badge);
    tr.appendChild(st);
    tr.appendChild(cell(NR.num(l.latency_ms), "num"));
    tr.appendChild(cell(NR.num(l.loss_pct), "num"));
    tr.appendChild(cell(NR.isNum(l.util) ? `${Math.round(l.util * 100)}%` : "n/a", "num"));
    tr.appendChild(cell(NR.num(l.throughput_mbps), "num"));
    body.appendChild(tr);
  }
}

// ---------- cost panel ----------
function ensureCostChart() {
  if (state.charts.cost) return state.charts.cost;
  state.charts.cost = new Chart($("cost-chart"), {
    type: "bar",
    data: { labels: [], datasets: [
      { label: "latency term", data: [], backgroundColor: COST_COLORS.latency, stack: "c" },
      { label: "loss term", data: [], backgroundColor: COST_COLORS.loss, stack: "c" },
      { label: "utilization term", data: [], backgroundColor: COST_COLORS.util, stack: "c" },
    ] },
    options: { responsive: true, maintainAspectRatio: false, animation: false,
      plugins: { legend: { position: "bottom" } },
      scales: { x: { stacked: true }, y: { stacked: true, beginAtZero: true, title: { display: true, text: "weighted cost" } } } },
  });
  return state.charts.cost;
}

function renderCost() {
  const route = state.routes.find((r) => r.flow === state.selectedFlow);
  const bars = NR.costBars(route);
  const note = $("cost-note");
  $("cost-flow-label").textContent = route ? `${route.flow}: ${(route.switches || []).join(" > ")}` : "";
  if (!route) { note.textContent = "No route yet."; return; }
  if (!bars.labels.length) {
    note.textContent = "No cost data yet: the controller explains a path after its first metrics snapshot.";
    $("cost-total").textContent = "";
  } else {
    const adaptive = route.mode === "adaptive" || route.mode === "latency_only";
    $("cost-total").textContent = `Sum of the bars: ${bars.total.toFixed(3)}`;
    note.textContent = adaptive
      ? "Each bar is the cost of one link: 0.4 x latency + 0.4 x loss + 0.2 x utilization squared. The router picks the path with the smallest sum."
      : `${route.mode} does not use these costs (it uses hop count or the static capacity weight). The bars show what the adaptive model would charge, for comparison.`;
  }
  const chart = ensureCostChart();
  chart.data.labels = bars.labels.map((l, i) => bars.status[i] === "down" ? `${l} (down)` : bars.status[i] === "unmeasured" ? `${l} (not measured)` : l);
  chart.data.datasets[0].data = bars.latency;
  chart.data.datasets[1].data = bars.loss;
  chart.data.datasets[2].data = bars.util;
  chart.update("none");
}

// ---------- live line charts (links of the selected flow) ----------
const CHART_DEFS = [
  { key: "latency", canvas: "latency-chart", field: "latency_ms", unit: "ms" },
  { key: "loss", canvas: "loss-chart", field: "loss_pct", unit: "%" },
  { key: "throughput", canvas: "throughput-chart", field: "throughput_mbps", unit: "Mbps" },
];
const LINE_COLORS = ["#0072B2", "#D55E00", "#009E73", "#CC79A7", "#E69F00", "#56B4E9", "#7a5195", "#a05d56", "#2f4b7c", "#665191", "#f95d6a", "#ff7c43", "#8a949a", "#2e9e5b"];

function pathLinkIds() {
  const route = state.routes.find((r) => r.flow === state.selectedFlow);
  const sw = (route && route.switches) || [];
  return new Set(sw.slice(1).map((s, i) => NR.linkId(sw[i], s)));
}

function createLineChart(def, linkIds) {
  const chart = new Chart($(def.canvas), {
    type: "line",
    data: { labels: [], datasets: linkIds.map((id, i) => ({ label: id, data: [], borderColor: LINE_COLORS[i % LINE_COLORS.length],
      backgroundColor: LINE_COLORS[i % LINE_COLORS.length], borderWidth: 2, pointRadius: 0, tension: 0.25, spanGaps: false })) },
    options: { responsive: true, maintainAspectRatio: false, animation: false, interaction: { mode: "index", intersect: false },
      plugins: { legend: { position: "bottom", labels: { usePointStyle: true, filter: (item) => { const c = state.charts[def.key]; return !c || c.isDatasetVisible(item.datasetIndex); } } } },
      scales: { y: { beginAtZero: true, title: { display: true, text: def.unit } }, x: { ticks: { maxTicksLimit: 6 } } } },
  });
  state.charts[def.key] = chart;
  return chart;
}

function renderCharts(metrics) {
  const links = metrics.links || [];
  const onPath = pathLinkIds();
  for (const def of CHART_DEFS) {
    const chart = state.charts[def.key] || createLineChart(def, links.map((l) => l.link));
    chart.data.datasets.forEach((ds, i) => chart.setDatasetVisibility(i, onPath.size === 0 || onPath.has(ds.label)));
  }
  if (metrics.timestamp === state.lastSnapshotTime) { for (const def of CHART_DEFS) state.charts[def.key].update("none"); return; }
  state.lastSnapshotTime = metrics.timestamp;
  const label = new Date(metrics.timestamp).toLocaleTimeString();
  const by = {};
  for (const l of links) by[l.link] = l;
  for (const def of CHART_DEFS) {
    const chart = state.charts[def.key];
    chart.data.labels.push(label);
    for (const ds of chart.data.datasets) { const l = by[ds.label]; ds.data.push(l && NR.isNum(l[def.field]) ? l[def.field] : null); }
    if (chart.data.labels.length > MAX_POINTS) { chart.data.labels.shift(); chart.data.datasets.forEach((ds) => ds.data.shift()); }
    chart.update("none");
  }
}

// ---------- event log ----------
const eventKey = (e) => e.id ?? `${e.timestamp}-${e.type}-${e.flow}`;

function renderEvents(events) {
  const signature = events.map(eventKey).join(",");
  if (signature === state.eventSignature) return;
  const firstLoad = state.eventSignature === null;
  const shrank = state.events.length > events.length;             // a mode set clears the log
  state.eventSignature = signature;
  if (shrank) { state.seenEvents.clear(); state.freshEvents.clear(); }
  for (const e of events) {
    const k = eventKey(e);
    if (!state.seenEvents.has(k)) {
      state.seenEvents.add(k);
      if (!firstLoad && !shrank) { state.freshEvents.add(k); setTimeout(() => { state.freshEvents.delete(k); drawEvents(); }, HIGHLIGHT_MS); }
    }
  }
  state.events = events;
  drawEvents();
}

function drawEvents() {
  const list = $("event-list"), count = $("event-count");
  list.replaceChildren();
  const matching = state.eventFilter === "all" ? state.events : state.events.filter((e) => e.type === state.eventFilter);
  const shown = matching.slice(-MAX_EVENTS).reverse();
  count.textContent = matching.length > shown.length ? `Showing the latest ${shown.length} of ${matching.length} events` : `Showing ${shown.length} of ${state.events.length} events`;
  if (!shown.length) {
    const li = document.createElement("li");
    li.className = "empty";
    li.textContent = state.events.length === 0 ? "No events yet. Events appear when a route changes or a link degrades." : "No events of this type.";
    list.appendChild(li);
    return;
  }
  for (const e of shown) {
    const li = document.createElement("li");
    if (state.freshEvents.has(eventKey(e))) li.className = "new";
    const time = document.createElement("span");
    time.className = "time";
    time.textContent = isNaN(new Date(e.timestamp)) ? "" : new Date(e.timestamp).toLocaleTimeString();
    const type = document.createElement("span");
    type.className = `type ${e.type}`;
    type.textContent = String(e.type).replaceAll("_", " ");
    const text = document.createElement("span");
    text.textContent = NR.eventText(e);
    li.append(time, type, text);
    list.appendChild(li);
  }
}

// ---------- wiring ----------
document.querySelectorAll(".filters button").forEach((btn) => btn.addEventListener("click", () => {
  state.eventFilter = btn.dataset.filter;
  document.querySelectorAll(".filters button").forEach((b) => b.setAttribute("aria-pressed", String(b === btn)));
  drawEvents();
}));
$("router-select").addEventListener("change", (e) => changeRouter(e.target.value));
$("flow-select").addEventListener("change", (e) => {
  state.selectedFlow = e.target.value;
  for (const def of CHART_DEFS) { const c = state.charts[def.key]; if (c) { c.data.labels = []; c.data.datasets.forEach((d) => { d.data = []; }); } }
  state.lastSnapshotTime = null;
  if (state.metrics) renderCharts(state.metrics);
  if (state.topology) drawMap();
  renderCost();
});

async function loadSource() {
  try {
    const info = await getJSON("source");
    $("source-badge").textContent = info.label;
    $("source-badge").className = "source-badge " + info.kind;
    const note = $("source-note");
    if (info.simulated) {
      note.textContent = info.kind === "replay"
        ? `${info.note || "Simulated recording."} Choosing a router here only changes the label.`
        : "Mock data: nothing here is measured. Values are simulated so the page can be developed without the network.";
      note.hidden = false;
    }
  } catch (e) { /* the badge keeps the server-rendered label */ }
}

async function loop() {
  try { await refresh(); } catch (e) { /* refresh handles its own errors */ }
  setTimeout(loop, POLL_MS);
}
loadSource();
loop();
