(function () {
  const AGENTS = ["scanner", "auditor", "analyst", "executor", "risk"];
  const LABELS = { scanner: "Scanner", auditor: "Auditor", analyst: "Analyst", executor: "Executor", risk: "Risk" };

  function dataPath() {
    const raw = (location.hash || "").replace(/^#/, "");
    const params = new URLSearchParams(raw);
    return (params.get("d") || "").trim();
  }

  function dataUrl(file) {
    const d = dataPath();
    return new URL("d/" + encodeURIComponent(d) + "/" + file, document.baseURI).toString();
  }

  function $(id) { return document.getElementById(id); }

  function money(n) {
    const v = Number(n);
    if (!Number.isFinite(v)) return "—";
    return "$" + v.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
  }

  function show(el, on) { el.classList.toggle("hidden", !on); }

  function setTab(name) {
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + name));
    document.querySelectorAll("nav.tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  }

  document.querySelectorAll("nav.tabs button").forEach((b) => {
    b.addEventListener("click", () => setTab(b.dataset.tab));
  });
  $("retry-btn").addEventListener("click", load);

  function render(state, activity, chart) {
    $("mode-pill").textContent = state.mode || "PAPER";
    $("agents-pill").textContent = state.agents_running ? "Agents on" : "Agents off";
    $("agents-pill").classList.toggle("off", !state.agents_running);
    $("balance").textContent = money(state.balance_usd);
    const ticket = state.ticket || {};
    $("ticket-line").textContent = ticket.message || ("Ticket " + money(ticket.effective_ticket_usd) + " · " + (ticket.effective_stack_pct || ticket.stack_pct) + "% of stack");
    $("home-note").textContent = state.agents_running
      ? "Night is running."
      : "Agents are not running yet. Balance is the paper starting stack.";

    const pos = state.positions || [];
    show($("positions-empty"), pos.length === 0);
    $("positions-list").innerHTML = pos.map((p) => {
      return '<div class="row"><span class="k">' + (p.name || p.mint) + '</span><span class="v">' + money(p.size_usd) + '</span></div>';
    }).join("");

    const grid = $("agents-grid");
    grid.innerHTML = AGENTS.map((k) => {
      const a = (state.agents || {})[k] || { status: "off" };
      return '<div class="agent-card"><div class="name">' + LABELS[k] + '</div><div class="status ' + a.status + '">' + a.status + '</div></div>';
    }).join("");

    const items = (activity && activity.items) || [];
    show($("activity-empty"), items.length === 0);
    $("activity-list").innerHTML = items.map((it) => {
      return '<div class="card"><div class="row"><span class="k">' + (it.title || it.kind) + '</span><span class="v">' + (it.detail || "") + '</span></div></div>';
    }).join("");

    $("fomo-handle").textContent = "@" + (state.fomo_handle || "");
    $("notifier").textContent = state.notifier || "";
    $("analyst-mode").textContent = state.analyst_mode || "";

    const s = state.settings || {};
    const rows = [
      ["Stop", s.risk && s.risk.stop_pct, "%"],
      ["Trail", s.risk && s.risk.trail_pct, "%"],
      ["Trail start", s.risk && s.risk.trail_start_pct, "%"],
      ["Stack %", s.executor && s.executor.stack_pct, "%"],
      ["Min ticket", s.executor && s.executor.min_ticket_usd, "usd"],
      ["Min liquidity", s.scanner && s.scanner.min_liquidity_usd, "usd"],
    ];
    $("settings-rows").innerHTML = rows.map((r) => {
      let v = r[1];
      if (v == null) v = "—";
      else if (r[2] === "usd") v = money(v);
      else v = String(v) + (r[2] === "%" ? "%" : "");
      return '<div class="row"><span class="k">' + r[0] + '</span><span class="v">' + v + '</span></div>';
    }).join("");

    if (window.DeskChart) {
      DeskChart.draw($("home-chart"), (chart && chart.series) || [{ t: state.updated_at, v: state.balance_usd }]);
    }
  }

  async function load() {
    show($("state-loading"), true);
    show($("state-error"), false);
    show($("screens"), false);
    if (!dataPath()) {
      show($("state-loading"), false);
      show($("state-error"), true);
      $("error-detail").textContent = "Open the private link you were sent. This page has no data path of its own.";
      return;
    }
    try {
      const bust = "t=" + Date.now();
      const [stateRes, actRes, chartRes] = await Promise.all([
        fetch(dataUrl("state.json") + "?" + bust, { cache: "no-store" }),
        fetch(dataUrl("activity.json") + "?" + bust, { cache: "no-store" }),
        fetch(dataUrl("chart.json") + "?" + bust, { cache: "no-store" }),
      ]);
      if (!stateRes.ok) throw new Error("state " + stateRes.status);
      const state = await stateRes.json();
      const activity = actRes.ok ? await actRes.json() : { items: [] };
      const chart = chartRes.ok ? await chartRes.json() : { series: [] };
      render(state, activity, chart);
      show($("state-loading"), false);
      show($("screens"), true);
    } catch (err) {
      show($("state-loading"), false);
      show($("state-error"), true);
      $("error-detail").textContent = "The desk data isn't reachable yet. " + (err && err.message ? err.message : "Try again in a minute.");
    }
  }

  window.addEventListener("hashchange", load);
  load();
})();
