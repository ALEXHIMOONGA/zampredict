/* Payment waiting screen.

   Polls the server until the deposit reaches a terminal state, then swaps the
   page into its success or failure form. Polling is what drives the deposit
   forward when no public callback URL is reachable, so it keeps going while the
   tab is hidden — the user may well have switched to their mobile money app. */
(function () {
  "use strict";

  const ZP = window.ZP;
  if (!ZP) return;

  const HEADLINES = {
    completed: "You are on Pro",
    failed: "The payment did not go through",
    rejected: "The payment was declined",
    cancelled: "The request expired",
    duplicate_ignored: "That request was a duplicate",
  };

  ZP.onReady(() => {
    const root = document.querySelector("[data-payment]");
    if (!root) return;

    const url = root.dataset.pollUrl;
    const interval = parseInt(root.dataset.pollInterval || "3000", 10);
    let seconds = parseInt(root.dataset.seconds || "0", 10);
    let finished = root.dataset.status === "completed" || root.querySelector('[data-pay-when="waiting"]').hidden;
    let failures = 0;
    let timer = null;
    let ticker = null;

    const icon = root.querySelector("[data-pay-icon]");
    const headline = root.querySelector("[data-pay-headline]");
    const message = root.querySelector("[data-pay-message]");
    const countdown = root.querySelector("[data-pay-countdown]");
    const panels = {
      waiting: root.querySelector('[data-pay-when="waiting"]'),
      success: root.querySelector('[data-pay-when="success"]'),
      failed: root.querySelector('[data-pay-when="failed"]'),
    };

    function show(which) {
      Object.keys(panels).forEach((key) => {
        if (panels[key]) panels[key].hidden = key !== which;
      });
    }

    function setIcon(tone, symbol) {
      if (!icon) return;
      icon.dataset.tone = tone;
      icon.classList.toggle("wait-pulse", tone === "brand");
      const use = icon.querySelector("use");
      if (use) use.setAttribute("href", "#i-" + symbol);
    }

    function settle(state) {
      finished = true;
      window.clearInterval(timer);
      window.clearInterval(ticker);
      if (headline) headline.textContent = HEADLINES[state.status] || "Payment finished";
      if (message) message.textContent = state.message;

      if (state.successful) {
        setIcon("success", "check-circle");
        show("success");
        ZP.toast("Payment received. Pro is switched on.", "success", "Thank you");
      } else {
        setIcon("danger", "alert-triangle");
        show("failed");
        ZP.toast(state.message, "warning", "Payment not completed");
      }
    }

    function apply(state) {
      seconds = state.seconds_remaining;
      if (state.terminal) {
        settle(state);
        return;
      }
      if (message) message.textContent = state.message;
    }

    async function poll() {
      if (finished) return;
      try {
        const payload = await ZP.fetchJson(url);
        failures = 0;
        apply(payload.data || payload);
      } catch (error) {
        failures += 1;
        // Three consecutive failures means the network, not a hiccup. Say so
        // once rather than silently spinning forever.
        if (failures === 3 && message) {
          message.textContent =
            "We cannot reach the server to check your payment. Keep this page open — we will keep trying.";
        }
      }
    }

    function tick() {
      if (finished) return;
      seconds = Math.max(0, seconds - 1);
      if (countdown) countdown.textContent = seconds;
      if (seconds === 0) poll();
    }

    if (!finished) {
      timer = window.setInterval(poll, interval);
      ticker = window.setInterval(tick, 1000);
      window.setTimeout(poll, 800);
    }

    const button = root.querySelector("[data-pay-check]");
    if (button) {
      button.addEventListener("click", () => {
        if (finished) {
          window.location.reload();
          return;
        }
        poll();
      });
    }
  });
})();
