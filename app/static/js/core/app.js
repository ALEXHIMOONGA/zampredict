/* ==========================================================================
   ZamPredict application shell
   Theme, navigation, toasts, dropdowns, modals, tabs, accordions, tables,
   counters and scroll reveal. No framework, no globals beyond `ZP`.
   ========================================================================== */

(function () {
  "use strict";

  const ZP = (window.ZP = window.ZP || {});
  const prefersReducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* --- Utilities ------------------------------------------------------- */
  const $ = (selector, scope) => (scope || document).querySelector(selector);
  const $$ = (selector, scope) => Array.from((scope || document).querySelectorAll(selector));

  ZP.$ = $;
  ZP.$$ = $$;

  ZP.formatMoney = function (value, decimals) {
    const amount = Number(value || 0);
    return "K" + amount.toLocaleString("en-ZM", {
      minimumFractionDigits: decimals === undefined ? 0 : decimals,
      maximumFractionDigits: decimals === undefined ? 0 : decimals,
    });
  };

  ZP.formatCompact = function (value) {
    const amount = Number(value || 0);
    const sign = amount < 0 ? "-" : "";
    const abs = Math.abs(amount);
    if (abs >= 1e9) return sign + "K" + (abs / 1e9).toFixed(2) + "B";
    if (abs >= 1e6) return sign + "K" + (abs / 1e6).toFixed(2) + "M";
    if (abs >= 1e4) return sign + "K" + (abs / 1e3).toFixed(1) + "K";
    return sign + "K" + abs.toLocaleString("en-ZM", { maximumFractionDigits: 0 });
  };

  ZP.formatNumber = function (value, decimals) {
    return Number(value || 0).toLocaleString("en-ZM", {
      minimumFractionDigits: decimals || 0,
      maximumFractionDigits: decimals === undefined ? 1 : decimals,
    });
  };

  /**
   * Run `fn` once the shell has booted.
   *
   * Deferred scripts execute after parsing, when readyState is already
   * "interactive", so `boot()` fires `zp:ready` before later modules in the
   * defer chain have had a chance to subscribe. Anything registering after the
   * event is therefore invoked immediately rather than waiting forever.
   */
  ZP.isReady = false;
  ZP.onReady = function (fn) {
    if (ZP.isReady) {
      fn();
    } else {
      document.addEventListener("zp:ready", function handler() {
        document.removeEventListener("zp:ready", handler);
        fn();
      });
    }
  };

  ZP.debounce = function (fn, wait) {
    let timer;
    return function () {
      const args = arguments;
      clearTimeout(timer);
      timer = setTimeout(() => fn.apply(this, args), wait || 220);
    };
  };

  ZP.csrfToken = function () {
    const meta = $('meta[name="csrf-token"]');
    return meta ? meta.getAttribute("content") : "";
  };

  ZP.fetchJson = async function (url, options) {
    const config = Object.assign(
      { headers: { "X-Requested-With": "XMLHttpRequest" }, credentials: "same-origin" },
      options || {}
    );
    if (config.body && typeof config.body !== "string") {
      config.body = JSON.stringify(config.body);
      config.headers["Content-Type"] = "application/json";
    }
    if ((config.method || "GET").toUpperCase() !== "GET") {
      config.headers["X-CSRFToken"] = ZP.csrfToken();
    }
    const response = await fetch(url, config);
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const message = (payload.error && payload.error.message) || "Request failed.";
      throw Object.assign(new Error(message), { status: response.status, payload });
    }
    return payload;
  };

  /* --- Theme ------------------------------------------------------------- */
  const THEME_KEY = "zampredict.theme";

  ZP.theme = {
    get() {
      try {
        return localStorage.getItem(THEME_KEY) || "light";
      } catch (e) {
        return "light";
      }
    },
    set(value) {
      document.documentElement.setAttribute("data-theme", value);
      try {
        localStorage.setItem(THEME_KEY, value);
      } catch (e) { /* storage may be blocked */ }
      document.dispatchEvent(new CustomEvent("zp:themechange", { detail: { theme: value } }));
    },
    toggle() {
      this.set(this.get() === "dark" ? "light" : "dark");
    },
  };

  function initTheme() {
    document.documentElement.setAttribute("data-theme", ZP.theme.get());
    $$("[data-theme-toggle]").forEach((button) => {
      button.addEventListener("click", () => ZP.theme.toggle());
    });
  }

  /* --- Toasts ------------------------------------------------------------ */
  const TOAST_ICONS = {
    success: "check-circle",
    danger: "alert-octagon",
    warning: "alert-triangle",
    info: "info",
  };

  ZP.toast = function (message, tone, title) {
    let stack = $(".toast-stack");
    if (!stack) {
      stack = document.createElement("div");
      stack.className = "toast-stack";
      stack.setAttribute("role", "status");
      stack.setAttribute("aria-live", "polite");
      document.body.appendChild(stack);
    }
    const kind = tone || "info";
    const node = document.createElement("div");
    node.className = "toast";
    node.dataset.tone = kind;
    node.innerHTML =
      '<svg class="icon toast-icon" aria-hidden="true"><use href="#i-' +
      (TOAST_ICONS[kind] || "info") +
      '"></use></svg>' +
      '<div class="toast-body">' +
      (title ? '<div class="toast-title">' + escapeHtml(title) + "</div>" : "") +
      escapeHtml(message) +
      "</div>" +
      '<button class="toast-close" type="button" aria-label="Dismiss">' +
      '<svg class="icon icon-sm" aria-hidden="true"><use href="#i-x"></use></svg></button>';

    const dismiss = () => {
      node.classList.add("is-leaving");
      setTimeout(() => node.remove(), 220);
    };
    node.querySelector(".toast-close").addEventListener("click", dismiss);
    stack.appendChild(node);
    setTimeout(dismiss, kind === "danger" ? 9000 : 5600);
  };

  function escapeHtml(value) {
    const div = document.createElement("div");
    div.textContent = value == null ? "" : String(value);
    return div.innerHTML;
  }
  ZP.escapeHtml = escapeHtml;

  function initFlashes() {
    $$("[data-flash]").forEach((node) => {
      ZP.toast(node.dataset.flashMessage, node.dataset.flashTone);
      node.remove();
    });
  }

  /* --- Sidebar ------------------------------------------------------------ */
  function initSidebar() {
    const toggle = $("[data-sidebar-toggle]");
    const scrim = $(".sidebar-scrim");
    if (toggle) {
      toggle.addEventListener("click", () => {
        document.body.classList.toggle("sidebar-open");
        toggle.setAttribute("aria-expanded", document.body.classList.contains("sidebar-open"));
      });
    }
    if (scrim) {
      scrim.addEventListener("click", () => document.body.classList.remove("sidebar-open"));
    }
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") document.body.classList.remove("sidebar-open");
    });
  }

  /* --- Dropdowns ----------------------------------------------------------- */
  function initDropdowns() {
    document.addEventListener("click", (event) => {
      const trigger = event.target.closest("[data-dropdown]");
      const openMenus = $$(".dropdown-menu.is-open");

      if (trigger) {
        event.preventDefault();
        const menu = $("#" + trigger.dataset.dropdown);
        openMenus.forEach((m) => {
          if (m !== menu) closeMenu(m);
        });
        if (menu) {
          const willOpen = !menu.classList.contains("is-open");
          menu.classList.toggle("is-open", willOpen);
          trigger.setAttribute("aria-expanded", String(willOpen));
        }
        return;
      }
      if (!event.target.closest(".dropdown-menu")) {
        openMenus.forEach(closeMenu);
      }
    });

    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") $$(".dropdown-menu.is-open").forEach(closeMenu);
    });

    function closeMenu(menu) {
      menu.classList.remove("is-open");
      const trigger = $('[data-dropdown="' + menu.id + '"]');
      if (trigger) trigger.setAttribute("aria-expanded", "false");
    }
  }

  /* --- Modals ---------------------------------------------------------------- */
  ZP.openModal = function (id) {
    const modal = $("#" + id);
    if (!modal) return;
    modal.classList.remove("hidden");
    modal.setAttribute("aria-hidden", "false");
    document.body.style.overflow = "hidden";
    const focusable = modal.querySelector(
      'input:not([type="hidden"]), select, textarea, button, [href]'
    );
    if (focusable) focusable.focus();
  };

  ZP.closeModal = function (modal) {
    if (typeof modal === "string") modal = $("#" + modal);
    if (!modal) return;
    modal.classList.add("hidden");
    modal.setAttribute("aria-hidden", "true");
    document.body.style.overflow = "";
  };

  function initModals() {
    document.addEventListener("click", (event) => {
      const opener = event.target.closest("[data-modal-open]");
      if (opener) {
        event.preventDefault();
        ZP.openModal(opener.dataset.modalOpen);
        return;
      }
      const closer = event.target.closest("[data-modal-close]");
      if (closer) {
        event.preventDefault();
        ZP.closeModal(closer.closest(".modal-backdrop"));
        return;
      }
      if (event.target.classList.contains("modal-backdrop")) ZP.closeModal(event.target);
    });
    document.addEventListener("keydown", (event) => {
      if (event.key === "Escape") {
        $$(".modal-backdrop:not(.hidden)").forEach((m) => ZP.closeModal(m));
      }
    });
  }

  /* --- Tabs -------------------------------------------------------------------- */
  function initTabs() {
    $$("[data-tabs]").forEach((group) => {
      const tabs = $$("[data-tab]", group);
      tabs.forEach((tab) => {
        tab.addEventListener("click", (event) => {
          event.preventDefault();
          const target = tab.dataset.tab;
          tabs.forEach((t) => {
            t.classList.toggle("is-active", t === tab);
            t.setAttribute("aria-selected", String(t === tab));
          });
          $$("[data-tab-panel]", group.parentElement || document).forEach((panel) => {
            panel.classList.toggle("is-active", panel.dataset.tabPanel === target);
          });
          document.dispatchEvent(new CustomEvent("zp:tabchange", { detail: { tab: target } }));
        });
      });
    });
  }

  /* --- Accordions ------------------------------------------------------------------ */
  function initAccordions() {
    $$(".accordion-trigger").forEach((trigger) => {
      const panel = trigger.nextElementSibling;
      if (!panel) return;
      trigger.setAttribute("aria-expanded", "false");
      trigger.addEventListener("click", () => {
        const open = trigger.getAttribute("aria-expanded") === "true";
        trigger.setAttribute("aria-expanded", String(!open));
        panel.classList.toggle("is-open", !open);
        panel.style.maxHeight = open ? "0px" : panel.scrollHeight + "px";
      });
    });
  }

  /* --- Tables: sorting shortcuts, selection, filters ------------------------------------ */
  function initTables() {
    $$("[data-select-all]").forEach((master) => {
      const scope = master.closest("form") || document;
      const boxes = () => $$('input[type="checkbox"][data-row-select]', scope);
      master.addEventListener("change", () => {
        boxes().forEach((box) => {
          box.checked = master.checked;
          box.closest("tr")?.classList.toggle("is-selected", master.checked);
        });
        updateBulkBar(scope);
      });
      scope.addEventListener("change", (event) => {
        if (event.target.matches('input[type="checkbox"][data-row-select]')) {
          event.target.closest("tr")?.classList.toggle("is-selected", event.target.checked);
          const all = boxes();
          master.checked = all.length > 0 && all.every((b) => b.checked);
          master.indeterminate = !master.checked && all.some((b) => b.checked);
          updateBulkBar(scope);
        }
      });
    });

    function updateBulkBar(scope) {
      const bar = $("[data-bulk-bar]", scope);
      if (!bar) return;
      const count = $$('input[type="checkbox"][data-row-select]:checked', scope).length;
      bar.classList.toggle("hidden", count === 0);
      const label = $("[data-bulk-count]", bar);
      if (label) label.textContent = count;
    }

    $$("[data-auto-submit]").forEach((control) => {
      control.addEventListener("change", () => control.form && control.form.submit());
    });

    $$("[data-search-input]").forEach((input) => {
      input.addEventListener(
        "input",
        ZP.debounce(() => input.form && input.form.submit(), 520)
      );
    });
  }

  /* --- Confirm actions --------------------------------------------------------------------- */
  function initConfirms() {
    document.addEventListener("submit", (event) => {
      const form = event.target;
      const message = form.dataset.confirm;
      if (message && !window.confirm(message)) {
        event.preventDefault();
        return;
      }
      const submitter = event.submitter;
      if (submitter && submitter.classList.contains("btn") && !form.dataset.noLoading) {
        submitter.classList.add("is-loading");
        submitter.disabled = true;
        setTimeout(() => {
          submitter.classList.remove("is-loading");
          submitter.disabled = false;
        }, 25000);
      }
    });
    document.addEventListener("click", (event) => {
      const link = event.target.closest("[data-confirm-link]");
      if (link && !window.confirm(link.dataset.confirmLink)) event.preventDefault();
    });
  }

  /* --- Animated counters -------------------------------------------------------------------- */
  function animateCounter(node) {
    const target = parseFloat(node.dataset.count);
    if (Number.isNaN(target)) return;
    const decimals = parseInt(node.dataset.countDecimals || "0", 10);
    const prefix = node.dataset.countPrefix || "";
    const suffix = node.dataset.countSuffix || "";
    const compact = node.dataset.countCompact === "true";
    const duration = prefersReducedMotion ? 0 : parseInt(node.dataset.countDuration || "1000", 10);
    const start = performance.now();

    function render(value) {
      if (compact) {
        node.textContent = ZP.formatCompact(value).replace("K", prefix || "K") + suffix;
      } else {
        node.textContent =
          prefix +
          value.toLocaleString("en-ZM", {
            minimumFractionDigits: decimals,
            maximumFractionDigits: decimals,
          }) +
          suffix;
      }
    }

    if (!duration) {
      render(target);
      return;
    }
    function step(now) {
      const progress = Math.min((now - start) / duration, 1);
      const eased = 1 - Math.pow(1 - progress, 3);
      render(target * eased);
      if (progress < 1) requestAnimationFrame(step);
      else render(target);
    }
    requestAnimationFrame(step);
  }

  function initCounters() {
    const nodes = $$("[data-count]");
    if (!nodes.length) return;
    if (!("IntersectionObserver" in window)) {
      nodes.forEach(animateCounter);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            animateCounter(entry.target);
            observer.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.25 }
    );
    nodes.forEach((node) => observer.observe(node));
  }

  /* --- Score rings --------------------------------------------------------------------------- */
  function initRings() {
    $$("[data-ring]").forEach((ring) => {
      const value = parseFloat(ring.dataset.ring) || 0;
      const circle = ring.querySelector(".value");
      if (!circle) return;
      const radius = circle.r.baseVal.value;
      const circumference = 2 * Math.PI * radius;
      circle.style.strokeDasharray = circumference;
      circle.style.strokeDashoffset = circumference;
      const tone =
        value < 30 ? "var(--danger)" :
        value < 50 ? "var(--warning)" :
        value < 68 ? "var(--info)" :
        value < 84 ? "var(--success)" : "var(--accent)";
      circle.style.stroke = tone;
      requestAnimationFrame(() => {
        setTimeout(() => {
          circle.style.strokeDashoffset = circumference * (1 - Math.min(value, 100) / 100);
        }, 120);
      });
    });
  }

  /* --- Meters ----------------------------------------------------------------------------------- */
  function initMeters() {
    $$("[data-meter]").forEach((meter) => {
      const fill = meter.querySelector(".meter-fill");
      if (!fill) return;
      const value = Math.max(0, Math.min(100, parseFloat(meter.dataset.meter) || 0));
      fill.style.width = "0%";
      requestAnimationFrame(() => setTimeout(() => (fill.style.width = value + "%"), 90));
    });
  }

  /* --- Scroll reveal ------------------------------------------------------------------------------- */
  function initReveal() {
    const nodes = $$(".reveal");
    if (!nodes.length) return;
    if (prefersReducedMotion || !("IntersectionObserver" in window)) {
      nodes.forEach((n) => n.classList.add("is-visible"));
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        entries.forEach((entry, index) => {
          if (entry.isIntersecting) {
            setTimeout(() => entry.target.classList.add("is-visible"), index * 55);
            observer.unobserve(entry.target);
          }
        });
      },
      { threshold: 0.12, rootMargin: "0px 0px -40px 0px" }
    );
    nodes.forEach((node) => observer.observe(node));
  }

  /* --- Sticky public nav ------------------------------------------------------------------------------- */
  function initStickyNav() {
    const nav = $(".public-nav");
    if (!nav) return;
    const onScroll = () => nav.classList.toggle("is-stuck", window.scrollY > 12);
    onScroll();
    window.addEventListener("scroll", onScroll, { passive: true });
  }

  /* --- Dropzone ------------------------------------------------------------------------------------------ */
  function initDropzone() {
    $$("[data-dropzone]").forEach((zone) => {
      const input = $("input[type=file]", zone.closest("form") || document);
      if (!input) return;
      const label = $("[data-dropzone-label]", zone);

      zone.addEventListener("click", () => input.click());
      zone.addEventListener("keydown", (event) => {
        if (event.key === "Enter" || event.key === " ") {
          event.preventDefault();
          input.click();
        }
      });
      ["dragenter", "dragover"].forEach((type) =>
        zone.addEventListener(type, (event) => {
          event.preventDefault();
          zone.classList.add("is-dragging");
        })
      );
      ["dragleave", "drop"].forEach((type) =>
        zone.addEventListener(type, (event) => {
          event.preventDefault();
          zone.classList.remove("is-dragging");
        })
      );
      zone.addEventListener("drop", (event) => {
        if (event.dataTransfer.files.length) {
          input.files = event.dataTransfer.files;
          input.dispatchEvent(new Event("change", { bubbles: true }));
        }
      });
      input.addEventListener("change", () => {
        if (label && input.files.length) {
          const file = input.files[0];
          label.textContent = file.name + " · " + (file.size / 1024).toFixed(0) + " KB";
        }
      });
    });
  }

  /* --- Keyboard shortcuts ------------------------------------------------------------------------------------ */
  function initShortcuts() {
    document.addEventListener("keydown", (event) => {
      const inField = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName);
      if (inField && event.key !== "Escape") return;
      if ((event.metaKey || event.ctrlKey) && event.key === "k") {
        const search = $("[data-global-search]");
        if (search) {
          event.preventDefault();
          search.focus();
        }
      }
      if (event.key === "?" && event.shiftKey) {
        const help = $("#shortcut-help");
        if (help) {
          event.preventDefault();
          ZP.openModal("shortcut-help");
        }
      }
    });
  }

  /* --- Boot ---------------------------------------------------------------------------------------------------- */
  function boot() {
    initTheme();
    initFlashes();
    initSidebar();
    initDropdowns();
    initModals();
    initTabs();
    initAccordions();
    initTables();
    initConfirms();
    initCounters();
    initRings();
    initMeters();
    initReveal();
    initStickyNav();
    initDropzone();
    initShortcuts();
    ZP.isReady = true;
    document.dispatchEvent(new CustomEvent("zp:ready"));
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", boot);
  } else {
    boot();
  }
})();
