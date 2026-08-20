/* ==========================================================================
   ZamPredict Simple — page behaviour

   Vanilla JS, no framework, and deliberately tiny: this interface is used on
   low-end phones over slow connections, so everything here has to justify its
   bytes. Two jobs only:

     1. Follow a background analysis run and refresh the page when it lands.
     2. Ask before deleting something.

   Everything else on the interface is a link or a form submit, which work
   with no JavaScript at all.
   ========================================================================== */

(function () {
  "use strict";

  const ZP = (window.ZP = window.ZP || {});

  // Poll gently. The run takes tens of seconds, so a two-second beat is
  // responsive enough and costs a data-conscious user almost nothing.
  const POLL_MS = 2000;
  // Stop after roughly five minutes. A run that has not finished by then is
  // stuck, and a spinner that never stops is worse than an honest message.
  const MAX_POLLS = 150;

  /* --- Friendly wording ---------------------------------------------------
     The server sends the pipeline's own step description, which is already
     written in plain language. These are the fallbacks for the moments when
     it has nothing to say. */
  const WAITING = "Getting ready…";
  const ALMOST = "Almost done…";
  const STUCK =
    "This is taking longer than usual. Your sales are safe — try again in a few minutes.";
  const FAILED =
    "We could not finish working out your numbers. Your sales are safe. Please try again in a few minutes.";

  function followAnalysis(panel) {
    const statusUrl = panel.dataset.statusUrl;
    const message = panel.querySelector("[data-analysis-message]");
    const bar = panel.querySelector("[data-analysis-bar]");
    const meter = panel.querySelector('[role="progressbar"]');
    if (!statusUrl) return;

    let polls = 0;

    function say(text) {
      if (message && text && message.textContent.trim() !== text) {
        message.textContent = text;
      }
    }

    function draw(percent) {
      const value = Math.max(0, Math.min(100, Number(percent) || 0));
      if (bar) bar.style.width = value + "%";
      if (meter) meter.setAttribute("aria-valuenow", String(value));
    }

    async function tick() {
      polls += 1;
      if (polls > MAX_POLLS) {
        say(STUCK);
        return;
      }

      let payload;
      try {
        payload = await ZP.fetchJson(statusUrl);
      } catch (error) {
        // A dropped connection on a phone is normal, not an error worth
        // reporting. Keep waiting quietly.
        window.setTimeout(tick, POLL_MS);
        return;
      }

      draw(payload.progress);

      if (payload.running) {
        say(payload.message || payload.step || WAITING);
        window.setTimeout(tick, POLL_MS);
        return;
      }

      if (payload.state === "failed") {
        draw(100);
        say(FAILED);
        panel.setAttribute("data-tone", "watch");
        return;
      }

      // Finished. Reload so every number on the page comes from the same
      // fresh answer, rather than patching one card and leaving the rest
      // showing the old figures.
      draw(100);
      say(ALMOST);
      window.setTimeout(function () {
        window.location.reload();
      }, 600);
    }

    window.setTimeout(tick, POLL_MS);
  }

  function confirmBeforeDelete(event) {
    const form = event.target.closest("form[data-confirm]");
    if (!form) return;
    if (!window.confirm(form.dataset.confirm)) {
      event.preventDefault();
    }
  }

  ZP.onReady(function () {
    document.querySelectorAll("[data-analysis-progress]").forEach(followAnalysis);
    document.addEventListener("submit", confirmBeforeDelete);
  });
})();
