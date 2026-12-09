// Comparison page: four routers per scenario, mean with 95 % confidence-interval whiskers.
// /api/results delivers the summary (computed in Python); lib.js shapes it for Chart.js.
"use strict";

const SCENARIO_ORDER = ["delay", "loss", "bandwidth", "link_fail", "multi_fail"];
const ROUTER_ORDER = ["hopcount", "ospf_static", "latency_only", "adaptive"];
const ROUTER_COLOR = { hopcount: "#999999", ospf_static: "#0072B2", latency_only: "#E69F00", adaptive: "#D55E00" };
const METRICS = [
  { key: "recovery_time_s", canvas: "recovery-chart", unit: "s" },
  { key: "packets_lost", canvas: "lost-chart", unit: "packets" },
  { key: "p95_latency_ms", canvas: "p95-chart", unit: "ms" },
  { key: "throughput_mbps", canvas: "throughput-chart", unit: "Mbps" },
  { key: "route_changes", canvas: "changes-chart", unit: "changes" },
  { key: "fairness_jain", canvas: "fairness-chart", unit: "" },
];
const charts = {};
const $ = (id) => document.getElementById(id);

// Draws the CI whiskers on top of the bars (small inline plugin, no extra library).
const whiskers = {
  id: "whiskers",
  afterDatasetsDraw(chart) {
    const { ctx } = chart;
    chart.data.datasets.forEach((ds, di) => {
      if (!chart.isDatasetVisible(di)) return;
      const meta = chart.getDatasetMeta(di);
      meta.data.forEach((bar, i) => {
        const lo = ds.low && ds.low[i], hi = ds.high && ds.high[i];
        if (!NR.isNum(lo) || !NR.isNum(hi) || (ds.n && ds.n[i] < 2)) return;
        const y = chart.scales.y, x = bar.x;
        ctx.save();
        ctx.strokeStyle = "#222"; ctx.lineWidth = 1.2;
        ctx.beginPath();
        ctx.moveTo(x, y.getPixelForValue(lo)); ctx.lineTo(x, y.getPixelForValue(hi));
        ctx.moveTo(x - 3, y.getPixelForValue(lo)); ctx.lineTo(x + 3, y.getPixelForValue(lo));
        ctx.moveTo(x - 3, y.getPixelForValue(hi)); ctx.lineTo(x + 3, y.getPixelForValue(hi));
        ctx.stroke(); ctx.restore();
      });
    });
  },
};

function drawChart(metric, scenarios, routers, summary) {
  if (charts[metric.key]) charts[metric.key].destroy();
  const bd = NR.barData(summary, metric.key, scenarios, routers);
  bd.datasets.forEach((d) => { d.backgroundColor = ROUTER_COLOR[d.label] || "#888"; });
  charts[metric.key] = new Chart($(metric.canvas), {
    type: "bar",
    data: bd,
    plugins: [whiskers],
    options: {
      responsive: true, maintainAspectRatio: false, animation: false,
      plugins: {
        legend: { position: "bottom" },
        tooltip: { callbacks: { label: (ctx) => {
          const d = ctx.dataset, i = ctx.dataIndex;
          const ci = NR.isNum(d.low[i]) && d.n[i] > 1 ? `, 95% CI [${d.low[i].toFixed(2)}, ${d.high[i].toFixed(2)}]` : "";
          return `${d.label}: ${NR.num(ctx.parsed.y, 2)} ${metric.unit} (n=${d.n[i]}${ci})`;
        } } },
      },
      scales: { y: { beginAtZero: true, title: { display: !!metric.unit, text: metric.unit } } },
    },
  });
}

function cellText(entry, key, digits) {
  const c = entry && entry[key];
  if (!c || !NR.isNum(c.mean)) return "n/a";
  const ci = c.n > 1 && NR.isNum(c.ci_low) ? ` [${c.ci_low.toFixed(digits)}, ${c.ci_high.toFixed(digits)}]` : "";
  return `${c.mean.toFixed(digits)}${ci}`;
}

function drawTable(summary) {
  const body = $("result-rows");
  body.replaceChildren();
  let censored = 0;
  for (const e of summary) {
    const tr = document.createElement("tr");
    const td = (t, cls) => { const c = document.createElement("td"); c.textContent = t; if (cls) c.className = cls; tr.appendChild(c); };
    td(e.scenario);
    td(e.router, "mode-" + e.router);
    td(String(e.n), "num");
    td(cellText(e, "recovery_time_s", 1) + (e.censored ? ` *${e.censored}` : ""), "num");
    td(cellText(e, "packets_lost", 0), "num");
    td(cellText(e, "p95_latency_ms", 1), "num");
    td(cellText(e, "throughput_mbps", 2), "num");
    td(cellText(e, "route_changes", 1), "num");
    body.appendChild(tr);
    censored += e.censored || 0;
  }
  $("censor-note").textContent = censored
    ? `* number of runs in which F1 did not recover before the fault was cleared; their recovery time is cut off at the fault duration (a lower bound, see experiments/PROTOCOL.md).`
    : "";
}

async function load() {
  const status = $("status"), err = $("error-banner");
  status.textContent = "Loading results...";
  err.hidden = true;
  let data;
  try {
    const res = await fetch("/api/results", { signal: AbortSignal.timeout(8000) });
    data = await res.json();
    if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  } catch (e) {
    err.textContent = `Could not load results: ${e.message}`;
    err.hidden = false;
    status.textContent = "Error";
    return;
  }
  $("sample-banner").hidden = data.kind !== "sample";
  $("dry-banner").hidden = data.kind !== "dry";
  const summary = data.summary || [];
  $("empty").hidden = summary.length > 0;
  $("charts").hidden = summary.length === 0;
  status.textContent = summary.length ? `${data.runs} runs (${data.kind === "sample" ? "SAMPLE DATA" : data.kind === "dry" ? "dry run" : "full study"})` : "No results";
  if (!summary.length) { drawTable([]); return; }
  const scenarios = NR.present(summary, "scenario", SCENARIO_ORDER), routers = NR.present(summary, "router", ROUTER_ORDER);
  METRICS.forEach((m) => drawChart(m, scenarios, routers, summary));
  drawTable(summary);
}

$("reload").addEventListener("click", load);
load();
