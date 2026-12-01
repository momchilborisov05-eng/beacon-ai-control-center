/* Beacon dashboard. Plain JavaScript + Chart.js, no build step. */
(() => {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const css = (name) => getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  const state = { dataset: "demo", service: null, colors: {}, charts: {} };

  const METRIC_LABELS = { cost_per_call: "cost per call", p95_ms: "p95 latency", error_rate: "error rate" };
  const SEVERITY_ORDER = { critical: 0, warning: 1, info: 2 };

  const money = (v) => "$" + (v >= 100 ? v.toFixed(0) : v >= 1 ? v.toFixed(2) : v.toFixed(4));
  const pct = (v) => (v * 100).toFixed(1) + "%";
  const secs = (ms) => (ms / 1000).toFixed(1) + " s";
  const int = (v) => Number(v).toLocaleString("en-US");
  const shortDay = (iso) => iso.slice(5);

  function el(tag, attrs = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else node.setAttribute(key, value);
    }
    for (const child of children) node.append(child);
    return node;
  }

  async function api(path) {
    const sep = path.includes("?") ? "&" : "?";
    const response = await fetch(`${path}${sep}dataset=${state.dataset}`);
    if (!response.ok) throw new Error(`${path} answered ${response.status}`);
    return response.json();
  }

  function chart(id, config) {
    if (state.charts[id]) state.charts[id].destroy();
    state.charts[id] = new Chart($(id), config);
  }

  function baseOptions(yFormat) {
    const grid = css("--grid"), muted = css("--muted");
    return {
      responsive: true,
      maintainAspectRatio: false,
      animation: false,
      interaction: { mode: "index", intersect: false },
      scales: {
        x: { grid: { display: false }, border: { color: css("--axis") },
             ticks: { color: muted, maxRotation: 0, autoSkipPadding: 14 } },
        y: { beginAtZero: true, grid: { color: grid }, border: { display: false },
             ticks: { color: muted, callback: yFormat, maxTicksLimit: 5 } },
      },
      plugins: {
        legend: { display: false },
        tooltip: { backgroundColor: css("--ink"), titleColor: css("--surface"),
                   bodyColor: css("--surface"), padding: 10, boxPadding: 4 },
      },
    };
  }

  // ---------- overview ----------

  function renderTiles(o) {
    const t = o.totals, a = o.open_alerts;
    const tiles = [
      ["Calls", int(t.calls), `${o.days} day(s) of data`],
      ["Cost", money(t.cost_usd), `${money(t.cost_per_call)} per call`],
      ["Error rate", pct(t.error_rate), "share of failed calls"],
      ["p95 latency", secs(t.p95_ms), `median ${secs(t.p50_ms)}`],
      ["Cached input", pct(t.cache_share), "tokens read from cache"],
      ["Open alerts", String(a.critical + a.warning + a.info), `${a.critical} critical, ${a.warning} warning`],
    ];
    $("tiles").replaceChildren(...tiles.map(([label, value, sub]) =>
      el("div", { class: "tile" },
        el("div", { class: "label", text: label }),
        el("div", { class: "value", text: value }),
        el("div", { class: "sub", text: sub }))));
  }

  function renderCost(o) {
    const withCost = o.services.filter((s) => s.cost_usd > 0);
    const datasets = withCost.map((s) => ({
      label: s.service,
      data: o.timeline.map((d) => (d.by_service[s.service] || { cost_usd: 0 }).cost_usd),
      backgroundColor: state.colors[s.service],
      borderColor: css("--surface"),
      borderWidth: { top: 2 },
      borderRadius: 2,
      maxBarThickness: 22,
    }));
    const options = baseOptions((v) => "$" + v);
    options.scales.x.stacked = true;
    options.scales.y.stacked = true;
    options.plugins.legend = { display: true, position: "bottom", align: "start",
      labels: { color: css("--ink-2"), boxWidth: 10, boxHeight: 10, padding: 14 } };
    options.plugins.tooltip.callbacks = {
      label: (c) => ` ${c.dataset.label}: ${money(c.parsed.y)}`,
      footer: (items) => "Total: " + money(items.reduce((sum, i) => sum + i.parsed.y, 0)),
    };
    chart("cost-chart", { type: "bar", data: { labels: o.timeline.map((d) => shortDay(d.day)), datasets }, options });
  }

  function renderAlerts(alerts) {
    alerts.sort((x, y) => SEVERITY_ORDER[x.severity] - SEVERITY_ORDER[y.severity]);
    $("alert-count").textContent = alerts.length ? `${alerts.length} open` : "";
    if (!alerts.length) {
      $("alerts").replaceChildren(el("li", { class: "muted", text: "No open alerts." }));
      return;
    }
    $("alerts").replaceChildren(...alerts.map((a) =>
      el("li", {},
        el("div", { class: "head" },
          el("span", { class: `pill ${a.severity}`, text: a.severity }),
          el("span", { text: a.service }),
          el("span", { class: "muted", text: a.rule })),
        el("div", { class: "msg", text: a.message }))));
  }

  function renderServices(o) {
    const rows = o.services.map((s) => {
      const name = el("td", {}, el("span", { class: "swatch", style: `background:${state.colors[s.service]}` }),
        document.createTextNode(s.title && s.title !== s.service ? `${s.service} · ${s.title}` : s.service));
      const has = s.calls > 0;
      const cells = [
        has ? int(s.calls) : "–", has ? money(s.cost_usd) : "–", has ? money(s.last7_cost) : "–",
        has ? money(s.cost_per_call) : "–", has ? secs(s.p95_ms) : "–", has ? pct(s.error_rate) : "–",
        has ? pct(s.cache_share) : "–",
        s.pass_rate === null ? "–" : `${pct(s.pass_rate)} (${s.agent_version})`,
      ].map((text) => el("td", { class: "num", text }));
      const status = s.sync_status === "ok" || s.sync_status === "pushed" ? "good" : "warning";
      const source = el("td", {}, el("span", { class: `pill ${status}`, text: s.sync_status.replace("_", " ") }));
      const tr = el("tr", { tabindex: "0", "data-service": s.service,
        "aria-selected": String(s.service === state.service) }, name, ...cells, source);
      const open = () => selectService(s.service);
      tr.addEventListener("click", open);
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); open(); } });
      return tr;
    });
    $("services").tBodies[0].replaceChildren(...rows);
  }

  function renderQuality(q) {
    const body = $("quality").tBodies[0];
    if (!q.comparisons.length) {
      body.replaceChildren(el("tr", {}, el("td", { colspan: "5", class: "muted wrap",
        text: "Needs two evaluation runs of the same suite to compare." })));
      return;
    }
    body.replaceChildren(...q.comparisons.map((c) => el("tr", {},
      el("td", { class: "wrap" }, el("div", { text: c.service }), el("div", { class: "muted small", text: c.suite })),
      el("td", {}, el("div", { text: c.before }), el("div", { class: "muted small", text: c.before_version })),
      el("td", {}, el("div", { text: c.after }), el("div", { class: "muted small", text: c.after_version })),
      el("td", { class: "num", text: c.p_value.toFixed(4) }),
      el("td", {}, el("span", { class: `pill ${c.significant ? "critical" : "good"}`,
        text: c.significant ? "significant drop" : "no significant drop" })))));
  }

  function renderAnomalies(a) {
    const fmt = (m, v) => (m === "error_rate" ? pct(v) : m === "p95_ms" ? secs(v) : money(v));
    const body = $("anomalies").tBodies[0];
    const rows = [...a.anomalies].sort((x, y) => (x.day < y.day ? 1 : -1));
    body.replaceChildren(...(rows.length ? rows.map((r) => el("tr", {},
      el("td", { class: "wrap" }, el("div", { text: r.service }), el("div", { class: "muted small", text: r.day })),
      el("td", { class: "wrap", text: `${METRIC_LABELS[r.metric]} ${r.direction}` }),
      el("td", { class: "num", text: fmt(r.metric, r.value) }),
      el("td", { class: "num", text: fmt(r.metric, r.usual) }),
      el("td", { class: "num", text: r.zscore.toFixed(1) })))
      : [el("tr", {}, el("td", { colspan: "5", class: "muted", text: "Nothing unusual." }))]));
    $("notes").replaceChildren(...a.notes.map((n) => el("li", { text: `${n.service}: ${n.reason}` })));
  }

  // ---------- one service ----------

  function metricChart(id, d, key, scale, yFormat, tipFormat) {
    const color = state.colors[d.service];
    const flagged = new Set(d.anomalies.filter((a) => a.metric === key).map((a) => a.day));
    const critical = css("--critical"), surface = css("--surface");
    const options = baseOptions(yFormat);
    options.plugins.tooltip.callbacks = {
      label: (c) => ` ${tipFormat(c.parsed.y)}` + (flagged.has(d.daily[c.dataIndex].day) ? "  (unusual day)" : ""),
    };
    chart(id, {
      type: "line",
      data: {
        labels: d.daily.map((r) => shortDay(r.day)),
        datasets: [{
          label: d.service,
          data: d.daily.map((r) => r[key] * scale),
          borderColor: color, borderWidth: 2, tension: 0,
          pointRadius: d.daily.map((r) => (flagged.has(r.day) ? 6 : 0)),
          pointHoverRadius: 6,
          pointBackgroundColor: d.daily.map((r) => (flagged.has(r.day) ? critical : color)),
          pointBorderColor: surface, pointBorderWidth: 2,
        }],
      },
      options,
    });
  }

  async function selectService(service) {
    state.service = service;
    for (const tr of $("services").tBodies[0].rows) {
      tr.setAttribute("aria-selected", String(tr.dataset.service === service));
    }
    const d = await api(`/api/services/${encodeURIComponent(service)}`);
    $("detail").hidden = false;
    $("detail-title").textContent = d.title && d.title !== d.service ? `${d.service} · ${d.title}` : d.service;
    const gate = $("detail-gate");
    gate.className = `pill ${d.gate.ok ? "good" : "critical"}`;
    gate.textContent = d.gate.ok ? "release gate: pass" : "release gate: fail";

    const facts = [];
    const fact = (label, value) => facts.push(el("span", {}, `${label} `, el("b", { text: value })));
    if (d.budget) {
      fact("Spent this month", `${money(d.budget.spent)} of ${money(d.budget.budget_usd)}`);
      fact("Projected", money(d.budget.projected));
      if (d.budget.exhausted_on) fact("Budget runs out", d.budget.exhausted_on);
    }
    if (d.models.length) fact("Models", d.models.map((m) => `${m.model} (${int(m.calls)})`).join(", "));
    if (d.approvals.total) {
      fact("Approvals", Object.entries(d.approvals.by_status).map(([k, v]) => `${v} ${k}`).join(", "));
    }
    if (d.quality.length) {
      const last = d.quality[d.quality.length - 1];
      fact("Newest evaluation", `${last.passed}/${last.scenarios} (${last.agent_version})`);
    }
    $("detail-facts").replaceChildren(...facts);

    const hasRuns = d.daily.length > 0;
    for (const id of ["d-cost", "d-p95", "d-err"]) $(id).closest(".grid").hidden = !hasRuns;
    $("detail-legend").hidden = !hasRuns;
    if (hasRuns) {
      metricChart("d-cost", d, "cost_per_call", 1, (v) => "$" + v, (v) => money(v));
      metricChart("d-p95", d, "p95_ms", 0.001, (v) => v, (v) => v.toFixed(1) + " s");
      metricChart("d-err", d, "error_rate", 100, (v) => v + "%", (v) => v.toFixed(1) + "%");
    }
    const lines = [...d.gate.reasons, ...d.notes.map((n) => n.reason)];
    $("detail-reasons").replaceChildren(...lines.map((text) => el("li", { text })));
  }

  // ---------- load ----------

  async function load() {
    $("error").hidden = true;
    try {
      const [o, alerts, quality, anomalies] = await Promise.all([
        api("/api/overview"), api("/api/alerts"), api("/api/quality"), api("/api/anomalies"),
      ]);
      state.colors = {};
      o.services.forEach((s, i) => { state.colors[s.service] = css(`--series-${(i % 8) + 1}`); });
      $("as-of").textContent = o.as_of ? `as of ${o.as_of}` : "";
      const empty = o.services.length === 0;
      $("empty").hidden = !empty;
      $("empty").textContent = state.dataset === "real"
        ? "No real data yet. Run  python -m beacon sync  (paths are in config/sources.yaml), or push events to POST /api/ingest/events."
        : "No demo data yet. Run  python -m beacon demo.";
      renderTiles(o);
      renderCost(o);
      renderAlerts(alerts.alerts);
      renderServices(o);
      renderQuality(quality);
      renderAnomalies(anomalies);
      const keep = o.services.find((s) => s.service === state.service);
      const first = keep || [...o.services].sort((x, y) => y.cost_usd - x.cost_usd)[0];
      if (first) await selectService(first.service);
      else $("detail").hidden = true;
    } catch (err) {
      $("error").hidden = false;
      $("error").textContent = `Could not load the data: ${err.message}`;
    }
  }

  for (const button of document.querySelectorAll(".switch button")) {
    button.addEventListener("click", () => {
      state.dataset = button.dataset.dataset;
      state.service = null;
      for (const b of document.querySelectorAll(".switch button")) {
        b.setAttribute("aria-pressed", String(b === button));
      }
      load();
    });
  }
  window.matchMedia("(prefers-color-scheme: dark)").addEventListener("change", load);
  load();
})();
