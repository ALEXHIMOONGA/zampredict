/* Dashboard: live counter polling and drill-down window switching. */
(function () {
  "use strict";

  const ZP = window.ZP;
  if (!ZP) return;

  ZP.onReady(() => {
    const strip = document.querySelector("[data-live-strip]");
    if (!strip) return;

    const endpoint = strip.dataset.liveStrip;
    const intervalMs = parseInt(strip.dataset.liveInterval || "45000", 10);
    let failures = 0;

    async function refresh() {
      if (document.hidden) return;
      try {
        const payload = await ZP.fetchJson(endpoint);
        const data = payload.data || payload;
        failures = 0;
        setValue("week_revenue", ZP.formatCompact(data.week_revenue));
        setValue("week_change_pct", (data.week_change_pct >= 0 ? "+" : "") + ZP.formatNumber(data.week_change_pct, 1) + "%");
        setValue("week_transactions", ZP.formatNumber(data.week_transactions, 0));
        setValue("week_customers", ZP.formatNumber(data.week_customers, 0));
        setValue("open_alerts", ZP.formatNumber(data.open_alerts, 0));

        const change = strip.querySelector('[data-live="week_change_pct"]');
        if (change) {
          change.classList.toggle("text-success", data.week_change_pct >= 0);
          change.classList.toggle("text-danger", data.week_change_pct < 0);
        }
        const stamp = strip.querySelector("[data-live-updated]");
        if (stamp) stamp.textContent = new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
      } catch (error) {
        failures += 1;
        if (failures === 3) {
          ZP.toast("Live figures are temporarily unavailable.", "warning");
        }
      }
    }

    function setValue(key, value) {
      const node = strip.querySelector('[data-live="' + key + '"]');
      if (node) node.textContent = value;
    }

    refresh();
    setInterval(refresh, intervalMs);
    document.addEventListener("visibilitychange", () => {
      if (!document.hidden) refresh();
    });
  });
  /* ------------------------------------------------------------------------
     Background analysis.

     A run takes twenty seconds to a minute, so "Refresh insights" submits to
     /analysis/run and the page then follows the job rather than reloading
     into a dashboard whose numbers have not changed yet. Progress comes from
     the server so a mid-run refresh picks up where it left off.
     --------------------------------------------------------------------- */
  ZP.onReady(() => {
    const STATUS_URL = "/analysis/status";
    const POLL_MS = 2500;
    const MAX_POLLS = 200;

    const form = document.querySelector("[data-analysis-form]");
    if (!form) return;

    const button = form.querySelector("button[type=submit]");
    const original = button ? button.innerHTML : "";
    let polling = false;

    function banner() {
      let node = document.querySelector("[data-analysis-banner]");
      if (node) return node;
      const main = document.getElementById("main");
      if (!main) return null;
      node = document.createElement("div");
      node.className = "plan-banner";
      node.setAttribute("data-analysis-banner", "");
      node.setAttribute("role", "status");
      node.setAttribute("aria-live", "polite");
      node.innerHTML =
        '<span class="grow"><strong data-analysis-step>Working…</strong> ' +
        '<span data-analysis-detail></span></span>' +
        '<span class="analysis-progress"><span data-analysis-bar></span></span>';
      main.insertBefore(node, main.firstChild);
      return node;
    }

    function paint(payload) {
      const node = banner();
      if (!node) return;
      const step = node.querySelector("[data-analysis-step]");
      const detail = node.querySelector("[data-analysis-detail]");
      const bar = node.querySelector("[data-analysis-bar]");
      if (step) step.textContent = payload.step || "Working…";
      if (detail) detail.textContent = payload.message || "";
      if (bar) bar.style.width = Math.max(4, Math.min(100, payload.progress || 0)) + "%";
    }

    function busy(on) {
      if (!button) return;
      button.disabled = on;
      button.innerHTML = on ? "Analysing…" : original;
    }

    async function follow() {
      if (polling) return;
      polling = true;
      busy(true);
      let polls = 0;

      async function tick() {
        polls += 1;
        if (polls > MAX_POLLS) {
          polling = false;
          busy(false);
          ZP.toast("The analysis is taking longer than usual. Your data is safe.", "warning");
          return;
        }
        let payload;
        try {
          payload = await ZP.fetchJson(STATUS_URL);
        } catch (error) {
          window.setTimeout(tick, POLL_MS);
          return;
        }
        paint(payload);
        if (payload.running) {
          window.setTimeout(tick, POLL_MS);
          return;
        }
        polling = false;
        busy(false);
        // The charts are rendered server-side, so a reload is the honest way
        // to show the new numbers rather than patching them in piecemeal.
        window.location.reload();
      }
      tick();
    }

    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      busy(true);
      try {
        const response = await fetch(form.action, {
          method: "POST",
          body: new FormData(form),
          headers: { "X-Requested-With": "XMLHttpRequest" },
          credentials: "same-origin",
        });
        const payload = await response.json();
        paint(payload);
        follow();
      } catch (error) {
        busy(false);
        ZP.toast("Could not start the analysis. Please try again.", "danger");
      }
    });

    // A run started elsewhere — an import, or another tab — is picked up on
    // load so the user is never looking at a stale page with no explanation.
    ZP.fetchJson(STATUS_URL)
      .then((payload) => {
        if (payload && payload.running) {
          paint(payload);
          follow();
        }
      })
      .catch(() => {});
  });
})();
