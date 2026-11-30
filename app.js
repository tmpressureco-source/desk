(function () {
  const AGENTS = ["scanner", "auditor", "analyst", "executor", "risk"];
  const LABELS = { scanner: "Scanner", auditor: "Auditor", analyst: "Analyst", executor: "Executor", risk: "Risk" };

  function hashParams() {
    const raw = (location.hash || "").replace(/^#/, "");
    return new URLSearchParams(raw);
  }

  function dataPath() {
    return (hashParams().get("d") || "").trim();
  }

  function coinParam() {
    return (hashParams().get("c") || "").trim();
  }

  function setHash(mut) {
    const p = hashParams();
    mut(p);
    const s = p.toString();
    const next = s ? "#" + s : "";
    if (next !== location.hash) history.replaceState(null, "", location.pathname + location.search + next);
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

  function show(el, on) { if (el) el.classList.toggle("hidden", !on); }

  function escapeHtml(s) {
    return String(s == null ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");
  }

  function fmtHb(ts) {
    if (!ts) return "";
    try {
      const d = new Date(ts);
      if (isNaN(d.getTime())) return "";
      return d.toLocaleString("en-US", { timeZone: "America/Los_Angeles", month: "short", day: "numeric", hour: "numeric", minute: "2-digit" }) + " PT";
    } catch (e) { return ""; }
  }

  function shortMint(m) {
    m = String(m || "");
    return m.length > 12 ? m.slice(0, 4) + "…" + m.slice(-4) : m;
  }

  function setTab(name) {
    if (name === "coin") return;
    document.querySelectorAll(".tab").forEach((t) => t.classList.toggle("active", t.id === "tab-" + name));
    document.querySelectorAll("nav.tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    $("screens") && $("screens").classList.toggle("coin-open", false);
    show($("coin-screen"), false);
    show($("screens"), true);
    setHash((p) => p.delete("c"));
  }

  document.querySelectorAll("nav.tabs button").forEach((b) => {
    b.addEventListener("click", () => setTab(b.dataset.tab));
  });
  $("retry-btn").addEventListener("click", load);
  $("coin-back").addEventListener("click", () => setTab("home"));

  function layerRow(layer) {
    const ok = layer.pass;
    const cls = ok === true || ok === 1 ? "ok" : (ok === false || ok === 0 ? "red" : "skip");
    const mark = ok === true || ok === 1 ? "OK" : (ok === false || ok === 0 ? "RED" : "—");
    return '<div class="layer ' + cls + '">'
      + '<span class="n">' + escapeHtml(layer.n) + '</span>'
      + '<span class="name">' + escapeHtml(layer.name || "") + '</span>'
      + '<span class="val">' + escapeHtml(layer.value || "") + '</span>'
      + '<span class="mark">' + mark + '</span>'
      + '</div>';
  }

  function openCoin(mint) {
    if (!mint) return;
    setHash((p) => p.set("c", mint));
    showCoin(mint);
  }

  async function showCoin(mint) {
    show($("state-loading"), false);
    show($("state-error"), false);
    show($("screens"), false);
    show($("coin-screen"), true);
    document.querySelectorAll("nav.tabs button").forEach((b) => b.classList.remove("active"));
    show($("coin-empty"), false);
    show($("coin-error"), false);
    show($("coin-body"), false);
    if (!mint) {
      show($("coin-empty"), true);
      return;
    }
    try {
      const res = await fetch(dataUrl("coin/" + encodeURIComponent(mint) + ".json") + "?t=" + Date.now(), { cache: "no-store" });
      if (!res.ok) throw new Error("coin " + res.status);
      const data = await res.json();
      const coin = data.coin || { mint: mint };
      const name = coin.name || coin.symbol || shortMint(coin.mint);
      const prices = data.prices || [];
      const last = prices.length ? prices[prices.length - 1].price_usd : null;
      const audit = data.audit;
      const scan = data.scan;
      const link = data.link || "";
      let html = '<div class="coin-head"><div class="label">Coin</div>'
        + '<div class="name">' + escapeHtml(name) + '</div>'
        + '<div class="sub">' + escapeHtml(coin.symbol || "") + (coin.symbol ? " · " : "") + escapeHtml(shortMint(coin.mint)) + '</div>'
        + '<div class="num">' + (last != null ? last : "—") + '</div></div>';
      html += '<div class="card"><h2>Price</h2><div class="chart-wrap"><canvas id="coin-chart" width="600" height="240"></canvas></div></div>';
      if (link) {
        html += '<div class="card"><h2>FOMO</h2><a class="fomo-link" href="' + escapeHtml(link) + '" target="_blank" rel="noopener">' + escapeHtml(link) + '</a></div>';
      }
      if (scan) {
        html += '<div class="card"><h2>Scanner</h2>'
          + '<div class="row"><span class="k">Verdict</span><span class="v">' + escapeHtml(scan.verdict || "—") + '</span></div>'
          + '<div class="row"><span class="k">Reason</span><span class="v">' + escapeHtml(scan.reason || "—") + '</span></div>'
          + '</div>';
      }
      if (audit && (audit.layers || []).length) {
        html += '<div class="card"><h2>Auditor</h2>'
          + '<div class="row"><span class="k">Result</span><span class="v">' + (audit.passed ? "Passed" : escapeHtml(audit.reason || "Rejected")) + '</span></div>'
          + '<div class="layers">' + (audit.layers || []).map(layerRow).join("") + '</div></div>';
      }
      $("coin-body").innerHTML = html;
      show($("coin-body"), true);
      if (window.DeskChart) {
        const series = prices.map((p) => ({ t: p.ts, v: p.price_usd }));
        DeskChart.draw($("coin-chart"), series.length ? series : [{ t: data.updated_at, v: last || 0 }]);
      }
    } catch (err) {
      show($("coin-error"), true);
      $("coin-error-detail").textContent = "The coin page isn't reachable. " + (err && err.message ? err.message : "");
    }
  }

  function renderAuditor(audits, err) {
    show($("auditor-error"), !!err);
    if (err) {
      $("auditor-error-detail").textContent = err;
      show($("auditor-empty"), false);
      $("auditor-body").innerHTML = "";
      return;
    }
    const items = (audits && audits.items) || [];
    show($("auditor-empty"), items.length === 0);
    if (!items.length) {
      $("auditor-body").innerHTML = "";
      return;
    }
    $("auditor-body").innerHTML = items.map((a) => {
      const name = a.name || a.symbol || shortMint(a.mint);
      const result = a.passed ? "Passed" : (a.reason || "Rejected");
      return '<div class="card audit-card" data-mint="' + escapeHtml(a.mint) + '">'
        + '<div class="row"><span class="k">' + escapeHtml(name) + '</span><span class="v">' + escapeHtml(result) + '</span></div>'
        + '<div class="layers">' + (a.layers || []).map(layerRow).join("") + '</div>'
        + '</div>';
    }).join("");
    $("auditor-body").querySelectorAll(".audit-card").forEach((el) => {
      el.addEventListener("click", () => openCoin(el.dataset.mint));
    });
  }

  function render(state, activity, chart, audits, auditsErr) {
    $("mode-pill").textContent = state.mode || "PAPER";
    $("agents-pill").textContent = state.agents_running ? "Agents on" : "Agents off";
    $("agents-pill").classList.toggle("off", !state.agents_running);
    $("balance").textContent = money(state.balance_usd);
    const ticket = state.ticket || {};
    $("ticket-line").textContent = ticket.message || ("Ticket " + money(ticket.effective_ticket_usd) + " · " + (ticket.effective_stack_pct || ticket.stack_pct) + "% of stack");
    $("home-note").textContent = state.agents_running
      ? "Night is running."
      : "Agents are not running yet. Balance is the paper starting stack.";
    $("agents-note").textContent = state.agents_running
      ? "Scanner, Auditor, Analyst, Executor and Risk are running in this process."
      : "Scanner, Auditor, Analyst, Executor and Risk are in this process, but the night is not started.";

    const pos = state.positions || [];
    show($("positions-empty"), pos.length === 0);
    const posEmpty = $("positions-empty");
    if (posEmpty && pos.length === 0) {
      posEmpty.querySelector("p").textContent = state.agents_running
        ? "No open trades right now."
        : "When the night starts, open trades will land here.";
    }
    $("positions-list").innerHTML = pos.map((p) => {
      return '<div class="row coin-link" data-mint="' + escapeHtml(p.mint) + '"><span class="k">' + escapeHtml(p.name || p.mint) + '</span><span class="v">' + money(p.size_usd) + '</span></div>';
    }).join("");

    const grid = $("agents-grid");
    grid.innerHTML = AGENTS.map((k) => {
      const a = (state.agents || {})[k] || { status: "off" };
      const hb = fmtHb(a.heartbeat);
      return '<div class="agent-card"><div class="name">' + LABELS[k] + '</div><div class="status ' + escapeHtml(a.status) + '">' + escapeHtml(a.status) + '</div>'
        + (hb ? '<div class="hb">' + escapeHtml(hb.replace("T", " ").slice(0, 19)) + '</div>' : "")
        + '</div>';
    }).join("");

    const items = (activity && activity.items) || [];
    show($("activity-empty"), items.length === 0);
    $("activity-list").innerHTML = items.slice(0, 20).map((it) => {
      const mint = it.mint ? ' data-mint="' + escapeHtml(it.mint) + '"' : "";
      return '<div class="row coin-link"' + mint + '><span class="k">' + escapeHtml(it.title || it.kind) + '</span><span class="v">' + escapeHtml(it.detail || "") + '</span></div>';
    }).join("");

    document.querySelectorAll(".coin-link[data-mint]").forEach((el) => {
      el.addEventListener("click", () => openCoin(el.dataset.mint));
    });

    renderAuditor(audits, auditsErr);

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
    const mint = coinParam();
    if (mint && dataPath()) {
      // Coin screen can load independently, but we still need the path.
      show($("state-loading"), false);
      show($("state-error"), false);
      await showCoin(mint);
      return;
    }
    show($("coin-screen"), false);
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
      const [stateRes, actRes, chartRes, audRes] = await Promise.all([
        fetch(dataUrl("state.json") + "?" + bust, { cache: "no-store" }),
        fetch(dataUrl("activity.json") + "?" + bust, { cache: "no-store" }),
        fetch(dataUrl("chart.json") + "?" + bust, { cache: "no-store" }),
        fetch(dataUrl("audits.json") + "?" + bust, { cache: "no-store" }),
      ]);
      if (!stateRes.ok) throw new Error("state " + stateRes.status);
      const state = await stateRes.json();
      const activity = actRes.ok ? await actRes.json() : { items: [] };
      const chart = chartRes.ok ? await chartRes.json() : { series: [] };
      let audits = { items: [] };
      let auditsErr = null;
      if (!audRes.ok) auditsErr = "The auditor feed isn't reachable.";
      else audits = await audRes.json();
      render(state, activity, chart, audits, auditsErr);
      show($("state-loading"), false);
      show($("screens"), true);
    } catch (err) {
      show($("state-loading"), false);
      show($("state-error"), true);
      $("error-detail").textContent = "The desk data isn't reachable yet. " + (err && err.message ? err.message : "Try again in a minute.");
    }
  }

  window.addEventListener("hashchange", load);
  window.openCoin = openCoin;
  window.setTab = setTab;
  load();
})();
