/* Checkout: keep the running total honest and stop the commonest mistake —
   picking the wrong network for the number that was typed. */
(function () {
  "use strict";

  const ZP = window.ZP;
  if (!ZP) return;

  const PREFIXES = {
    "096": "mtn", "076": "mtn",
    "097": "airtel", "077": "airtel",
    "095": "zamtel", "075": "zamtel",
  };

  const NETWORK_NAMES = { mtn: "MTN", airtel: "Airtel", zamtel: "Zamtel" };

  ZP.onReady(() => {
    const form = document.querySelector('form input[name="billing_cycle"]');
    if (!form) return;

    const cycles = Array.from(document.querySelectorAll('input[name="billing_cycle"]'));
    const networks = Array.from(document.querySelectorAll('input[name="network"]'));
    const phone = document.querySelector("[data-phone-input]");
    const hint = document.querySelector("[data-phone-hint]");
    const total = document.querySelector("[data-summary-total]");
    const cycleLabel = document.querySelector("[data-summary-cycle]");
    const periodLabel = document.querySelector("[data-summary-period]");

    function updateSummary() {
      const chosen = cycles.find((input) => input.checked);
      if (!chosen || !total) return;
      const annual = chosen.dataset.cycle === "annual";
      total.textContent = "K" + ZP.formatNumber(chosen.dataset.amount, 0);
      if (cycleLabel) cycleLabel.textContent = annual ? "Once a year" : "Every month";
      if (periodLabel) periodLabel.textContent = annual ? "The next 12 months" : "The next 30 days";
    }

    /* Normalise whatever was typed to a local 0XX number so the prefix can be
       read the same way the server reads it. */
    function localPrefix(raw) {
      let digits = (raw || "").replace(/\D/g, "");
      if (digits.startsWith("00")) digits = digits.slice(2);
      if (digits.startsWith("260")) digits = "0" + digits.slice(3);
      else if (digits.length === 9 && /^[97]/.test(digits)) digits = "0" + digits;
      return digits.length >= 3 ? digits.slice(0, 3) : "";
    }

    function syncNetwork() {
      if (!phone || !hint) return;
      const detected = PREFIXES[localPrefix(phone.value)];
      if (!detected) {
        hint.hidden = true;
        return;
      }
      const match = networks.find((input) => input.value === detected);
      if (match && !match.checked && !match.disabled) {
        match.checked = true;
        hint.textContent = "That is " + NETWORK_NAMES[detected] + " — we have selected it for you.";
      } else {
        hint.textContent = NETWORK_NAMES[detected] + " number recognised.";
      }
      hint.hidden = false;
    }

    cycles.forEach((input) => input.addEventListener("change", updateSummary));
    if (phone) {
      phone.addEventListener("input", ZP.debounce(syncNetwork, 180));
      phone.addEventListener("blur", syncNetwork);
    }

    updateSummary();
    syncNetwork();
  });
})();
