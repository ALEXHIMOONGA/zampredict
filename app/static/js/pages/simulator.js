/* What-if simulator: live recomputation as levers move. */
(function () {
  "use strict";

  const ZP = window.ZP;
  if (!ZP) return;

  ZP.onReady(() => {
    const panel = document.querySelector("[data-simulator]");
    if (!panel) return;

    const endpoint = panel.dataset.simulator;
    const form = document.getElementById("simulator-form");
    const status = document.querySelector("[data-sim-status]");
    const sliders = Array.from(form.querySelectorAll("input[type=range]"));
    const horizonInput = form.querySelector("[name=horizon]");

    function readAssumptions() {
      const assumptions = {};
      sliders.forEach((slider) => {
        assumptions[slider.name] = parseFloat(slider.value);
      });
      form.querySelectorAll("input[type=number][data-lever]").forEach((input) => {
        assumptions[input.name] = parseFloat(input.value || "0");
      });
      return assumptions;
    }

    function paintSliderValue(slider) {
      const output = form.querySelector('[data-lever-value="' + slider.name + '"]');
      if (!output) return;
      const unit = slider.dataset.unit || "";
      const value = parseFloat(slider.value);
      const decimals = Math.abs(value) < 10 && slider.step && parseFloat(slider.step) < 1 ? 2 : 0;
      let text;
      if (unit === "K") text = ZP.formatCompact(value);
      else if (unit === "x") text = value.toFixed(2) + "×";
      else if (unit === "") text = value.toFixed(2);
      else if (unit.length > 1) text = (value > 0 ? "+" : "") + value.toFixed(0) + " " + unit;
      else text = (value > 0 ? "+" : "") + value.toFixed(decimals) + unit;
      output.textContent = text;
      output.classList.toggle("text-muted", Math.abs(value - parseFloat(slider.dataset.default || "0")) < 1e-6);
    }

    function setBusy(busy) {
      panel.classList.toggle("is-busy", busy);
      if (status) status.textContent = busy ? "Recalculating…" : "Up to date";
    }

    function paintOutcome(key, value, format) {
      const node = document.querySelector('[data-outcome="' + key + '"]');
      if (!node) return;
      if (format === "money") node.textContent = ZP.formatCompact(value);
      else if (format === "percent") node.textContent = ZP.formatNumber(value, 1) + "%";
      else if (format === "days") node.textContent = value == null ? "—" : "Day " + value;
      else node.textContent = ZP.formatNumber(value, 0);
    }

    function paintDelta(key, value, suffix) {
      const node = document.querySelector('[data-delta="' + key + '"]');
      if (!node) return;
      const positive = value >= 0;
      node.textContent = (positive ? "+" : "") + ZP.formatNumber(value, 1) + (suffix || "%");
      node.dataset.direction = value > 0.05 ? "up" : value < -0.05 ? "down" : "flat";
    }

    const run = ZP.debounce(async () => {
      setBusy(true);
      try {
        const payload = await ZP.fetchJson(endpoint, {
          method: "POST",
          body: {
            assumptions: readAssumptions(),
            horizon: horizonInput ? parseInt(horizonInput.value, 10) : 90,
          },
        });
        const result = payload.data || payload;

        paintOutcome("revenue", result.projection.revenue, "money");
        paintOutcome("gross_profit", result.projection.gross_profit, "money");
        paintOutcome("net_profit", result.projection.net_profit, "money");
        paintOutcome("net_margin_pct", result.projection.net_margin_pct, "percent");
        paintOutcome("closing_cash", result.projection.closing_cash, "money");
        paintOutcome("minimum_cash", result.projection.minimum_cash, "money");
        paintOutcome("breakeven_day", result.projection.breakeven_day, "days");
        paintOutcome("headcount", result.projection.headcount, "number");

        paintDelta("revenue", result.delta.revenue_pct);
        paintDelta("net_profit", result.delta.net_profit_pct);
        paintDelta("net_margin_pct", result.delta.net_margin_pct, "pp");
        paintDelta("closing_cash", result.delta.closing_cash === 0 ? 0 :
          (result.delta.closing_cash / Math.max(Math.abs(result.baseline.closing_cash), 1)) * 100);

        const narrative = document.querySelector("[data-sim-narrative]");
        if (narrative) narrative.textContent = result.narrative;

        const warnings = document.querySelector("[data-sim-warnings]");
        if (warnings) {
          warnings.innerHTML = "";
          (result.warnings || []).forEach((message) => {
            const item = document.createElement("div");
            item.className = "callout callout-warning mb-2";
            item.innerHTML =
              '<svg class="icon callout-icon" aria-hidden="true"><use href="#i-alert-triangle"></use></svg>' +
              '<div class="callout-body">' + ZP.escapeHtml(message) + "</div>";
            warnings.appendChild(item);
          });
          warnings.classList.toggle("hidden", !(result.warnings || []).length);
        }

        if (result.charts) {
          ZP.charts.update("sim-chart-revenue", result.charts.revenue);
          ZP.charts.update("sim-chart-profit", result.charts.profit);
          ZP.charts.update("sim-chart-cash", result.charts.cash);
        }
      } catch (error) {
        ZP.toast(error.message, "danger");
      } finally {
        setBusy(false);
      }
    }, 260);

    sliders.forEach((slider) => {
      slider.dataset.default = slider.dataset.default || slider.value;
      paintSliderValue(slider);
      slider.addEventListener("input", () => {
        paintSliderValue(slider);
        run();
      });
    });

    form.querySelectorAll("input[type=number][data-lever]").forEach((input) => {
      input.addEventListener("change", run);
    });
    if (horizonInput) horizonInput.addEventListener("change", run);

    const resetButton = document.querySelector("[data-sim-reset]");
    if (resetButton) {
      resetButton.addEventListener("click", () => {
        sliders.forEach((slider) => {
          slider.value = slider.dataset.default;
          paintSliderValue(slider);
        });
        run();
      });
    }

    const presets = document.querySelectorAll("[data-sim-preset]");
    presets.forEach((button) => {
      button.addEventListener("click", () => {
        const preset = JSON.parse(button.dataset.simPreset);
        sliders.forEach((slider) => {
          if (preset[slider.name] !== undefined) slider.value = preset[slider.name];
          paintSliderValue(slider);
        });
        presets.forEach((b) => b.classList.toggle("is-active", b === button));
        run();
      });
    });
  });
})();
