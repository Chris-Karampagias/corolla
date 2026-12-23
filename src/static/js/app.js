// Theme, the installable app and the maps. Loaded on every page.

(() => {
  // --- Theme: "auto" follows the phone; "light" / "dark" are fixed. -------
  const media = matchMedia("(prefers-color-scheme: dark)");

  function mode() {
    return localStorage.getItem("theme") || "auto";
  }

  function apply() {
    const dark = mode() === "dark" || (mode() === "auto" && media.matches);
    document.documentElement.classList.toggle("dark", dark);
    const meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.content = dark ? "#0f151b" : "#e9edf2";
    window.dispatchEvent(new CustomEvent("themechange", { detail: { dark } }));
  }

  media.addEventListener("change", () => mode() === "auto" && apply());

  window.corollaTheme = {
    mode,
    set(value) {
      if (value === "auto") localStorage.removeItem("theme");
      else localStorage.setItem("theme", value);
      apply();
    },
    toggle() {
      this.set(document.documentElement.classList.contains("dark") ? "light" : "dark");
    },
  };

  // --- Installable app ------------------------------------------------------
  if ("serviceWorker" in navigator) {
    addEventListener("load", () => navigator.serviceWorker.register("/sw.js").catch(() => {}));
  }

  // Filters: leave empty fields out of the address.
  document.addEventListener("htmx:configRequest", (event) => {
    if (event.detail.verb !== "get") return;
    for (const [key, value] of Object.entries(event.detail.parameters)) {
      if (value === "") delete event.detail.parameters[key];
    }
  });

  // --- Maps (Leaflet, loaded only on pages that have one) ------------------
  // OpenStreetMap's own tiles (no key). The dark look is a CSS filter on the
  // tile layer, so the routes and pins on top keep their true colours.
  const TILES = "https://tile.openstreetmap.org/{z}/{x}/{y}.png";
  const ATTRIBUTION = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';

  function css(name) {
    return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
  }

  function isDark() {
    return document.documentElement.classList.contains("dark");
  }

  const CAR_ICON =
    '<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M19 17h2c.6 0 1-.4 1-1v-3c0-.9-.7-1.7-1.5-1.9C18.7 10.6 16 10 16 10s-1.3-1.4-2.2-2.3c-.5-.4-1.1-.7-1.8-.7H5c-.6 0-1.1.4-1.4.9l-1.4 2.9A3.7 3.7 0 0 0 2 12v4c0 .6.4 1 1 1h2"/><circle cx="7" cy="17" r="2"/><path d="M9 17h6"/><circle cx="17" cy="17" r="2"/></svg>';

  window.CorollaMap = {
    create(element, options = {}) {
      const map = L.map(element, {
        zoomControl: options.zoom !== false,
        scrollWheelZoom: false,
        dragging: options.dragging !== false,
        attributionControl: true,
        ...options.leaflet,
      });
      map.attributionControl.setPrefix(false);
      L.tileLayer(TILES, {
        attribution: ATTRIBUTION,
        maxZoom: 19,
        // OSM asks sites to say who they are: send the origin, not the page.
        referrerPolicy: "strict-origin-when-cross-origin",
      }).addTo(map);
      const onTheme = () => map.fire("corolla:theme");
      window.addEventListener("themechange", onTheme);
      map.on("unload", () => window.removeEventListener("themechange", onTheme));
      return map;
    },

    // A route as runs of electric (blue) and engine (amber) driving.
    route(map, points) {
      if (!points.length) return null;
      const runs = [];
      let run = null;
      for (const [lat, lon, ev] of points) {
        if (!run || run.ev !== ev) {
          const start = run ? run.latlngs[run.latlngs.length - 1] : null;
          run = { ev, latlngs: start ? [start] : [] };
          runs.push(run);
        }
        run.latlngs.push([lat, lon]);
      }
      const group = L.featureGroup().addTo(map);
      const lines = runs.map((r) =>
        L.polyline(r.latlngs, { weight: 5, opacity: 0.95, lineCap: "round", lineJoin: "round" }).addTo(group),
      );
      const ends = [points[0], points[points.length - 1]].map((p, i) =>
        L.circleMarker([p[0], p[1]], { radius: 6, weight: 3, fillOpacity: 1 })
          .bindTooltip(i ? "Άφιξη" : "Αναχώρηση")
          .addTo(group),
      );
      const paint = () => {
        runs.forEach((r, i) => lines[i].setStyle({ color: css(r.ev ? "--ev" : "--engine") }));
        ends.forEach((m, i) =>
          m.setStyle({ color: css("--card"), fillColor: i ? css("--foreground") : css("--card"), weight: 3 }),
        );
        ends[0].setStyle({ color: css("--foreground") });
      };
      paint();
      map.on("corolla:theme", paint);
      map.fitBounds(group.getBounds(), { padding: [24, 24] });
      return group;
    },

    car(map, lat, lon, label) {
      const icon = L.divIcon({ className: "", html: `<span class="car-pin">${CAR_ICON}</span>`, iconSize: [36, 36], iconAnchor: [18, 18] });
      return L.marker([lat, lon], { icon, title: label || "" }).addTo(map);
    },

    // Where the car goes: a single-hue heat map of the route points.
    heat(map, cells) {
      if (!cells.length) return null;
      const weights = cells.map((c) => Math.log1p(c[2]));
      const max = Math.max(...weights);
      let layer = null;
      const draw = () => {
        if (layer) map.removeLayer(layer);
        const ev = css("--ev");
        layer = L.heatLayer(
          cells.map((c, i) => [c[0], c[1], weights[i]]),
          {
            radius: 14,
            blur: 16,
            max,
            minOpacity: 0.25,
            gradient: isDark()
              ? { 0.2: "#1d3a5c", 0.5: ev, 0.85: "#9cc8ff", 1: "#e6f1ff" }
              : { 0.2: "#bcd6f5", 0.5: ev, 0.85: "#0f4c98", 1: "#082c5c" },
          },
        ).addTo(map);
      };
      draw();
      map.on("corolla:theme", draw);
      map.fitBounds(L.latLngBounds(cells.map((c) => [c[0], c[1]])), { padding: [16, 16] });
      return layer;
    },

    places(map, places, onPick) {
      return places.map((p) => {
        const icon = L.divIcon({ className: "", html: `<span class="place-pin">${p.rank}</span>`, iconSize: [24, 24], iconAnchor: [12, 12] });
        const marker = L.marker([p.lat, p.lon], { icon }).addTo(map);
        marker.bindTooltip(`${p.name || "Μέρος " + p.rank}: ${p.visits} επισκέψεις`);
        if (onPick) marker.on("click", () => onPick(p));
        return marker;
      });
    },
  };
})();

/* The files of a document in a window over the page: arrows, swipe,
   Esc or a click outside to close. Each thumbnail is a link to the file, so
   it still opens on its own without the script. */
window.docViewer = () => ({
  pages: [],
  index: 0,
  touchX: null,

  get page() {
    return this.pages[this.index] || {};
  },

  // A search result can send you to a page of a PDF: data-open on the same element.
  init() {
    const src = this.$el.dataset.open;
    if (!src) return;
    this.pages = [{ src, image: false, title: this.$el.dataset.openTitle || "" }];
    this.index = 0;
    this.$nextTick(() => this.$refs.viewer.showModal());
  },

  showPage(event) {
    const link = event.currentTarget;
    const group = link.closest("[data-doc]");
    this.pages = [...group.querySelectorAll("[data-page]")].map((a) => ({
      src: a.getAttribute("href"),
      image: a.dataset.image === "1",
      title: group.dataset.doc,
    }));
    this.index = Math.max(0, this.pages.findIndex((p) => p.src === link.getAttribute("href")));
    this.$refs.viewer.showModal();
  },

  closeViewer() {
    this.$refs.viewer.close();
  },

  step(by) {
    const n = this.pages.length;
    if (n > 1) this.index = (this.index + by + n) % n;
  },

  swipeStart(event) {
    this.touchX = event.changedTouches[0].clientX;
  },

  swipeEnd(event) {
    if (this.touchX === null) return;
    const dx = event.changedTouches[0].clientX - this.touchX;
    this.touchX = null;
    if (Math.abs(dx) > 50) this.step(dx < 0 ? 1 : -1);
  },
});

// --- Seconds since something started (a command, a question), for every
// element with data-since="<unix seconds>" while it waits. -----------------
setInterval(() => {
  for (const el of document.querySelectorAll("[data-since]")) {
    const seconds = Math.max(0, Math.round(Date.now() / 1000 - Number(el.dataset.since)));
    el.textContent = seconds < 120 ? `${seconds} δ.` : `${Math.floor(seconds / 60)} λ. ${seconds % 60} δ.`;
  }
}, 1000);

// --- The Βοηθός (assistant.html): your question shows at once; the server
// answers in the background, and the pending answer asks for itself every
// 2 seconds, so leaving the page loses nothing. Enter sends, Shift+Enter is a new line.
(() => {
  const form = () => document.getElementById("chat-form");
  const field = () => document.getElementById("chat-input");

  function grow() {
    const box = field();
    if (!box) return;
    box.style.height = "auto";
    box.style.height = `${box.scrollHeight}px`;
  }

  function send(text) {
    const box = field();
    if (!box || !text.trim()) return;
    box.value = text;
    form().requestSubmit();
  }

  document.addEventListener("input", (event) => event.target.id === "chat-input" && grow());
  document.addEventListener("keydown", (event) => {
    if (event.target.id !== "chat-input" || event.key !== "Enter" || event.shiftKey || event.isComposing) return;
    event.preventDefault();
    if (event.target.value.trim()) form().requestSubmit();
  });
  document.addEventListener("click", (event) => {
    const suggestion = event.target.closest?.("[data-ask]");
    if (suggestion) send(suggestion.dataset.ask);
  });
  // One question at a time: while an answer is being written, Enter and the
  // button wait (the server refuses a second one too).
  const busy = () => Boolean(document.querySelector("#chat-log [data-pending]"));
  function syncBusy() {
    const button = form()?.querySelector("button");
    if (button) button.toggleAttribute("data-busy", busy());
  }

  function note(textContent) {
    const bubble = document.createElement("div");
    bubble.className = "chat-msg";
    bubble.dataset.role = "assistant";
    bubble.dataset.failed = "";
    bubble.innerHTML = '<div class="chat-answer"><p></p></div>';
    bubble.querySelector("p").textContent = textContent;
    document.getElementById("chat-log").append(bubble);
  }

  document.addEventListener("htmx:beforeRequest", (event) => {
    if (event.target.id !== "chat-form") return;
    if (busy()) {
      event.preventDefault();
      document.querySelector("#chat-log [data-pending]")?.scrollIntoView({ block: "start", behavior: "smooth" });
      return;
    }
    const box = field();
    const bubble = document.createElement("div");
    bubble.className = "chat-msg";
    bubble.dataset.role = "user";
    const text = document.createElement("p");
    text.textContent = box.value.trim();
    bubble.append(text);
    document.getElementById("chat-log").append(bubble);
    document.getElementById("chat-suggestions")?.remove();
    box.value = "";
    grow();
  });
  document.addEventListener("htmx:afterRequest", (event) => {
    if (event.target.id !== "chat-form") return;
    if (!event.detail.successful) {
      note(event.detail.xhr?.status === 409
        ? "Περίμενε πρώτα την απάντηση στην προηγούμενη ερώτηση."
        : "Δεν μπόρεσα να στείλω την ερώτηση: δεν υπάρχει σύνδεση ή ο server δεν απάντησε. Δοκίμασε ξανά.");
    }
    document.getElementById("chat-log").lastElementChild?.scrollIntoView({ block: "start", behavior: "smooth" });
    field()?.focus();
  });
  // An answer that has just arrived: bring it into view.
  document.addEventListener("htmx:load", (event) => {
    const el = event.detail.elt;
    if (el?.matches?.("#chat-log [data-answered]")) el.scrollIntoView({ block: "start", behavior: "smooth" });
    if (el?.closest?.("#chat-log")) syncBusy();
  });
  document.addEventListener("DOMContentLoaded", () => {
    const log = document.getElementById("chat-log");
    if (log?.lastElementChild) log.lastElementChild.scrollIntoView({ block: "start" });
    syncBusy();
  });
})();

// --- Search: the pop-up from the header (Ctrl K, ⌘K or /). ---------------
// The input asks /search/ through htmx as you type; the arrow keys move the
// highlighted result and Enter opens it.
(() => {
  const dialog = () => document.getElementById("search");
  const input = () => document.getElementById("search-input");
  const results = () => [...document.querySelectorAll("#search-results [data-result]")];
  let active = 0;

  function select(index) {
    const items = results();
    if (!items.length) {
      active = 0;
      input()?.removeAttribute("aria-activedescendant");
      return;
    }
    active = (index + items.length) % items.length;
    items.forEach((item, i) => item.setAttribute("aria-selected", String(i === active)));
    items[active].scrollIntoView({ block: "nearest" });
    input().setAttribute("aria-activedescendant", items[active].id);
  }

  function open() {
    const box = dialog();
    if (!box || box.open) return;
    box.showModal();
    const field = input();
    field.focus();
    field.select();
    field.dispatchEvent(new Event("search-open"));
  }

  function close() {
    dialog()?.close();
  }

  window.corollaSearch = { open, close };

  document.addEventListener("keydown", (event) => {
    const typing = event.target.closest?.("input, textarea, select, [contenteditable]");
    if ((event.key === "k" || event.key === "K") && (event.ctrlKey || event.metaKey)) {
      event.preventDefault();
      dialog()?.open ? close() : open();
    } else if (event.key === "/" && !typing && !dialog()?.open) {
      event.preventDefault();
      open();
    }
  });

  document.addEventListener("keydown", (event) => {
    if (event.target !== input()) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      select(active + 1);
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      select(active - 1);
    } else if (event.key === "Enter") {
      event.preventDefault();
      const item = results()[active];
      if (item) item.click();
    }
  });

  document.addEventListener("htmx:afterSwap", (event) => {
    if (event.target.id === "search-results") select(0);
    // «Σχετικά» arrives later: keep the highlighted result, or take the first.
    if (event.target.id === "search-related") select(active);
  });
  document.addEventListener("mousemove", (event) => {
    const item = event.target.closest?.("#search-results [data-result]");
    if (item) select(results().indexOf(item));
  });
  document.addEventListener("click", (event) => {
    // A click on the dim backdrop (the dialog itself, outside its panel) closes it.
    if (event.target === dialog()) close();
  });
  // Coming back with the browser's Back button: start closed.
  window.addEventListener("pageshow", (event) => event.persisted && close());

  // The shortcut as this computer writes it.
  document.addEventListener("DOMContentLoaded", () => {
    const mac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent);
    document.querySelectorAll("[data-search-shortcut]").forEach((el) => (el.textContent = mac ? "⌘K" : "Ctrl K"));
  });
})();

// --- Rows of chips that scroll sideways: start at the chosen one. ----------
document.addEventListener("DOMContentLoaded", () => {
  for (const row of document.querySelectorAll("[data-chips]")) {
    const chosen = row.querySelector("[aria-current]");
    if (chosen) row.scrollLeft = chosen.offsetLeft - row.offsetLeft - (row.clientWidth - chosen.offsetWidth) / 2;
  }
});
