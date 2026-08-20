/* ==========================================================================
   Chart runtime
   Figures are produced server-side by app/services/charts/builder.py and
   embedded as JSON. This module renders them, keeps them in sync with the
   active theme, handles resize, and provides PNG export.
   ========================================================================== */

(function () {
  "use strict";

  const ZP = (window.ZP = window.ZP || {});
  const instances = new Map();

  const DARK_OVERRIDES = {
    font: { color: "#A5B0C4" },
    xaxis: { gridcolor: "#1E2941", linecolor: "#1E2941", tickfont: { color: "#7C8798" }, zerolinecolor: "#1E2941" },
    yaxis: { gridcolor: "#1E2941", linecolor: "#1E2941", tickfont: { color: "#7C8798" }, zerolinecolor: "#1E2941" },
    yaxis2: { gridcolor: "#1E2941", tickfont: { color: "#7C8798" } },
    legend: { font: { color: "#7C8798" } },
    hoverlabel: { bgcolor: "#E9EDF5", bordercolor: "#E9EDF5", font: { color: "#101828" } },
    polar: {
      bgcolor: "rgba(0,0,0,0)",
      radialaxis: { gridcolor: "#1E2941", tickfont: { color: "#7C8798" } },
      angularaxis: { gridcolor: "#1E2941", tickfont: { color: "#A5B0C4" } },
    },
  };

  function deepMerge(target, source) {
    Object.keys(source).forEach((key) => {
      if (
        source[key] &&
        typeof source[key] === "object" &&
        !Array.isArray(source[key]) &&
        target[key] &&
        typeof target[key] === "object"
      ) {
        deepMerge(target[key], source[key]);
      } else {
        target[key] = Array.isArray(source[key]) ? source[key].slice() : source[key];
      }
    });
    return target;
  }

  function themedLayout(layout) {
    const clone = JSON.parse(JSON.stringify(layout || {}));
    if (document.documentElement.getAttribute("data-theme") === "dark") {
      deepMerge(clone, JSON.parse(JSON.stringify(DARK_OVERRIDES)));
    }
    return clone;
  }

  ZP.charts = {
    /** Render a figure spec into a container element (or its id). */
    render(target, figure) {
      const node = typeof target === "string" ? document.getElementById(target) : target;
      if (!node || !window.Plotly || !figure) return null;
      node.innerHTML = "";
      const layout = themedLayout(figure.layout);
      if (node.dataset.chartHeight) layout.height = parseInt(node.dataset.chartHeight, 10);
      const config = Object.assign({ responsive: true, displaylogo: false }, figure.config || {});
      window.Plotly.newPlot(node, figure.data || [], layout, config);
      instances.set(node, figure);
      return node;
    },

    /** Update an already-rendered chart in place (used by the simulator). */
    update(target, figure) {
      const node = typeof target === "string" ? document.getElementById(target) : target;
      if (!node || !window.Plotly || !figure) return;
      if (!instances.has(node)) return this.render(node, figure);
      window.Plotly.react(node, figure.data || [], themedLayout(figure.layout), figure.config || {});
      instances.set(node, figure);
    },

    /** Render every [data-chart] element from its embedded JSON payload. */
    mountAll(scope) {
      const root = scope || document;
      Array.from(root.querySelectorAll("[data-chart]")).forEach((node) => {
        const payloadId = node.dataset.chart;
        const script = document.getElementById(payloadId);
        if (!script) return;
        try {
          ZP.charts.render(node, JSON.parse(script.textContent));
        } catch (error) {
          node.innerHTML =
            '<div class="empty-state"><p class="text-subtle text-sm">This chart could not be rendered.</p></div>';
          if (window.console) console.error("Chart render failed:", payloadId, error);
        }
      });
    },

    /** Fetch a figure from the API and render it. */
    async load(target, url) {
      const node = typeof target === "string" ? document.getElementById(target) : target;
      if (!node) return;
      node.innerHTML = '<div class="chart-loading"><div class="spinner"></div></div>';
      try {
        const payload = await ZP.fetchJson(url);
        ZP.charts.render(node, payload.data);
      } catch (error) {
        node.innerHTML =
          '<div class="empty-state"><p class="text-subtle text-sm">' +
          ZP.escapeHtml(error.message) +
          "</p></div>";
      }
    },

    /** Export a rendered chart to PNG. */
    download(target, filename) {
      const node = typeof target === "string" ? document.getElementById(target) : target;
      if (!node || !window.Plotly) return;
      window.Plotly.downloadImage(node, {
        format: "png",
        width: 1400,
        height: 720,
        scale: 2,
        filename: filename || "zampredict-chart",
      });
    },

    resizeAll() {
      if (!window.Plotly) return;
      instances.forEach((_, node) => {
        if (node.isConnected) window.Plotly.Plots.resize(node);
      });
    },

    retheme() {
      if (!window.Plotly) return;
      instances.forEach((figure, node) => {
        if (node.isConnected) {
          window.Plotly.react(node, figure.data || [], themedLayout(figure.layout), figure.config || {});
        }
      });
    },
  };

  ZP.onReady(() => {
    ZP.charts.mountAll();

    document.addEventListener("click", (event) => {
      const button = event.target.closest("[data-chart-download]");
      if (!button) return;
      event.preventDefault();
      ZP.charts.download(button.dataset.chartDownload, button.dataset.chartFilename);
    });

    window.addEventListener("resize", ZP.debounce(() => ZP.charts.resizeAll(), 220));
    document.addEventListener("zp:themechange", () => ZP.charts.retheme());
    document.addEventListener("zp:tabchange", () => setTimeout(() => ZP.charts.resizeAll(), 60));
  });
})();
