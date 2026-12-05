/* OpenAlbedo home (the globe hero and Maps showcase are in home_hero.js)
   2. Scroll-driven 3D city: real Bhubaneswar buildings coloured by modeled heat
      (static/data/landing_city.json, baked by scripts/build_landing_city.py).
   3. Live one-room calculator on GET /api/v1/model/roof. */
(() => {
  "use strict";
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  /* ---------- 2. 3D city ---------- */
  (() => {
    const sec = document.querySelector("[data-hc]");
    if (!sec || !("IntersectionObserver" in window)) return;
    const $ = (s) => sec.querySelector(s);
    const hud = { metric: $("[data-hc-metric]"), value: $("[data-hc-value]"), sub: $("[data-hc-sub]"), ramp: $("[data-hc-ramp]"), lo: $("[data-hc-lo]"), hi: $("[data-hc-hi]") };
    const tip = $("[data-hc-tip]");

    const RAMPS = {
      t: { stops: [34, "#ffd470", 38, "#f2601d", 42, "#7a1408"], css: "linear-gradient(90deg,#ffd470,#f2601d,#7a1408)", lo: "34 °C", hi: "42 °C", label: "Room temperature, hottest hour" },
      wb: { stops: [29, "#ffe3a3", 31, "#f2601d", 33, "#7a1408"], css: "linear-gradient(90deg,#ffe3a3,#f2601d,#7a1408)", lo: "29 °C", hi: "33 °C", label: "Indoor wet-bulb, hottest hour" },
    };
    const STEPS = {
      heat: { metric: "t", k: 0, plan: false },
      wetbulb: { metric: "wb", k: 0, plan: false },
      cool: { metric: "t", k: 1, plan: false },
      plan: { metric: "wb", k: 0, plan: true },
    };
    let map = null, data = null, cur = { metric: "t", k: 0, plan: false }, animK = null, shown = NaN;

    // Pinned versions with Subresource Integrity: the browser refuses a tampered CDN file.
    const SRI = {
      "https://unpkg.com/maplibre-gl@5.1.0/dist/maplibre-gl.js": "sha384-TVqWxbDHWILsUUzJNOvfZ9KwUw3sPdYRiGed9YeAkFlxMjTG8vRl2HDuYAsTh11I",
      "https://unpkg.com/maplibre-gl@5.1.0/dist/maplibre-gl.css": "sha384-Nq6PQ+9vJPvw7U/VfDELyrWoGQMsy0gi6QShhaSrGzkpF5KkM40csg2leky+YMTd",
    };
    function loadScript(src) {
      return new Promise((res, rej) => { const s = document.createElement("script"); s.src = src; if (SRI[src]) { s.integrity = SRI[src]; s.crossOrigin = "anonymous"; } s.onload = res; s.onerror = rej; document.head.append(s); });
    }
    function loadCss(href) { const l = document.createElement("link"); l.rel = "stylesheet"; l.href = href; if (SRI[href]) { l.integrity = SRI[href]; l.crossOrigin = "anonymous"; } document.head.append(l); }

    const lazy = new IntersectionObserver(async (entries) => {
      if (!entries[0].isIntersecting) return;
      lazy.disconnect();
      try {
        loadCss("https://unpkg.com/maplibre-gl@5.1.0/dist/maplibre-gl.css");
        const [d] = await Promise.all([
          fetch("/static/data/landing_city.json?v=3").then((r) => r.json()),
          typeof maplibregl === "undefined" ? loadScript("https://unpkg.com/maplibre-gl@5.1.0/dist/maplibre-gl.js") : Promise.resolve(),
        ]);
        data = d; prepare(); init();
      } catch (_) { /* keep the static poster */ }
    }, { rootMargin: "600px 0px" });
    lazy.observe(sec);

    function prepare() {
      // Priority for the "plan" step: wet-bulb relief weighted towards the hottest rooms.
      // People and cost both scale with roof area, so per-m² ranking needs no area term.
      const scored = data.features.filter((f) => !f.properties.x).map((f) => {
        const p = f.properties; return [f, Math.max(0, p.wb - p.wbc) * (1 + Math.max(0, p.wb - 32))];
      }).sort((a, b) => b[1] - a[1]);
      const n = Math.round(scored.length * 0.15);
      scored.forEach(([f], i) => { f.properties.p = i < n; });
    }

    function valueExpr(metric, k) {
      const a = metric, b = metric === "t" ? "tc" : "wbc";
      return ["+", ["*", ["get", a], 1 - k], ["*", ["get", b], k]];
    }
    function colourExpr() {
      if (cur.plan) return ["case", ["get", "p"], "#1252cf", ["get", "x"], "#c9ccd1", "#e6e1d6"];
      return ["interpolate", ["linear"], valueExpr(cur.metric, cur.k), ...RAMPS[cur.metric].stops];
    }
    function paint() { if (map && map.getLayer("hc-b")) map.setPaintProperty("hc-b", "fill-extrusion-color", colourExpr()); }

    function mean(metric, k) {
      let s = 0; const fs = data.features;
      const b = metric === "t" ? "tc" : "wbc";
      for (const f of fs) s += f.properties[metric] * (1 - k) + f.properties[b] * k;
      return s / fs.length;
    }
    function updateHud(k = cur.k) {
      if (!data) return;
      const r = RAMPS[cur.metric];
      if (cur.plan) {
        const n = data.features.filter((f) => f.properties.p).length;
        hud.metric.textContent = "First phase";
        countTo(n, 0, "");
        hud.sub.textContent = `roofs of ${data.features.length.toLocaleString()}, chosen for the most relief where rooms are hottest`;
        hud.ramp.style.background = "linear-gradient(90deg,#1252cf 0 15%,#e6e1d6 15% 100%)";
        hud.lo.textContent = "coat first"; hud.hi.textContent = "later";
        hud.value.style.color = "#1252cf";
        return;
      }
      hud.metric.textContent = r.label + (k > 0.5 ? " · coated" : "");
      hud.ramp.style.background = r.css; hud.lo.textContent = r.lo; hud.hi.textContent = r.hi;
      if (cur.metric === "wb") {
        const above = data.features.filter((f) => f.properties.wb >= 32).length;
        hud.sub.textContent = `${Math.round((100 * above) / data.features.length)}% of rooms above 32 °C · average shown`;
      } else hud.sub.textContent = `average of ${data.features.length.toLocaleString()} buildings`;
      countTo(mean(cur.metric, k), 1, " °C");
      hud.value.style.color = k > 0.5 ? "#1252cf" : "";
    }
    let countRaf;
    function countTo(target, dp, unit) {
      cancelAnimationFrame(countRaf);
      const from = Number.isFinite(shown) ? shown : target, t0 = performance.now(), dur = reduceMotion ? 0 : 900;
      const tick = (now) => {
        const u = dur ? Math.min(1, (now - t0) / dur) : 1, e = 1 - Math.pow(1 - u, 3);
        shown = from + (target - from) * e;
        hud.value.textContent = `${shown.toFixed(dp)}${unit}`;
        if (u < 1) countRaf = requestAnimationFrame(tick);
      };
      countRaf = requestAnimationFrame(tick);
    }

    function setStep(name) {
      const s = STEPS[name]; if (!s) return;
      const metricChanged = s.metric !== cur.metric || s.plan !== cur.plan;
      const fromK = metricChanged ? s.k : cur.k;
      cur = { metric: s.metric, k: fromK, plan: s.plan };
      if (metricChanged) shown = NaN;
      cancelAnimationFrame(animK);
      if (fromK !== s.k && !reduceMotion) {
        const t0 = performance.now();
        const step = (now) => {
          const u = Math.min(1, (now - t0) / 1100), e = u < .5 ? 2 * u * u : 1 - Math.pow(-2 * u + 2, 2) / 2;
          cur.k = fromK + (s.k - fromK) * e; paint();
          if (u < 1) animK = requestAnimationFrame(step);
        };
        animK = requestAnimationFrame(step);
      } else { cur.k = s.k; paint(); }
      updateHud(s.k); // HUD counts to the destination value while colours blend
    }

    function init() {
      const isNarrow = window.innerWidth < 760;
      map = new maplibregl.Map({
        container: $("[data-hc-map]"),
        style: "https://tiles.openfreemap.org/styles/positron",
        center: data.center, zoom: isNarrow ? 15.4 : 16.1, pitch: 58, bearing: -24,
        interactive: false, attributionControl: { compact: true },
      });
      map.on("load", () => {
        map.addSource("hc", { type: "geojson", data });
        map.addLayer({
          id: "hc-b", type: "fill-extrusion", source: "hc",
          paint: { "fill-extrusion-color": colourExpr(), "fill-extrusion-height": ["*", ["get", "h"], 1.15], "fill-extrusion-opacity": 0.95, "fill-extrusion-vertical-gradient": true },
        });
        sec.classList.add("is-ready");
        updateHud(); spin(); hover();
      });

      // Steps drive the map state.
      const stepObs = new IntersectionObserver((entries) => {
        entries.forEach((e) => { if (e.isIntersecting) setStep(e.target.dataset.step); });
      }, { rootMargin: "-45% 0px -45% 0px" });
      sec.querySelectorAll("[data-step]").forEach((el) => stepObs.observe(el));
    }

    // Slow orbit while the section is on screen.
    let spinning = false, raf;
    function spin() {
      if (reduceMotion) return;
      new IntersectionObserver((entries) => {
        spinning = entries[0].isIntersecting;
        cancelAnimationFrame(raf);
        if (spinning) { let last = performance.now(); const go = (now) => { map.setBearing(map.getBearing() + (now - last) * 0.0016); last = now; raf = requestAnimationFrame(go); }; raf = requestAnimationFrame(go); }
      }).observe(sec);
    }

    function hover() {
      const canvas = map.getCanvasContainer();
      canvas.addEventListener("mousemove", (e) => {
        const r = canvas.getBoundingClientRect(); const pt = [e.clientX - r.left, e.clientY - r.top];
        const f = map.queryRenderedFeatures(pt, { layers: ["hc-b"] })[0];
        if (!f) { tip.hidden = true; return; }
        const p = f.properties; const coated = cur.k > 0.5 && !p.x;
        tip.textContent = `${p.m} · room ${(coated ? p.tc : p.t).toFixed(1)} °C · wet-bulb ${(coated ? p.wbc : p.wb).toFixed(1)} °C${p.x ? " · not suitable for coating" : ""}`;
        tip.style.left = `${pt[0]}px`; tip.style.top = `${pt[1]}px`; tip.hidden = false;
      });
      canvas.addEventListener("mouseleave", () => { tip.hidden = true; });
    }
  })();

  /* ---------- 3. one-room calculator ---------- */
  (() => {
    const box = document.querySelector("[data-hk]");
    if (!box) return;
    const q = (s) => box.querySelector(s);
    const out = (k) => q(`[data-hk="${k}"]`);
    const T_MIN = 28, T_MAX = 66; // bar scale, °C
    let timer, ctrl;

    function read() {
      return {
        roof: (box.querySelector("input[name=hk-roof]:checked") || {}).value || "metal",
        t_amb: q('[data-hk-in="t_amb"]').value,
        rh: q('[data-hk-in="rh"]').value,
      };
    }
    async function run() {
      const v = read();
      q('[data-hk-out="t_amb"]').textContent = `${(+v.t_amb).toFixed(1)} °C`;
      q('[data-hk-out="rh"]').textContent = `${v.rh} %`;
      if (ctrl) ctrl.abort(); ctrl = new AbortController();
      box.classList.add("is-loading");
      try {
        const r = await fetch(`/api/v1/model/roof?roof=${v.roof}&t_amb=${v.t_amb}&rh=${v.rh}`, { signal: ctrl.signal });
        if (!r.ok) throw new Error(String(r.status));
        const j = await r.json();
        const h = (t) => `${Math.max(4, Math.min(100, ((t - T_MIN) / (T_MAX - T_MIN)) * 100))}%`;
        q('[data-hk-bar="today"]').style.height = h(j.today.t_in_c);
        q('[data-hk-bar="cool"]').style.height = h(j.cool_roof.t_in_c);
        out("today_t").textContent = `${j.today.t_in_c.toFixed(1)} °C`;
        out("cool_t").textContent = `${j.cool_roof.t_in_c.toFixed(1)} °C`;
        out("today_wb").textContent = `wet-bulb ${j.today.t_wb_in_c.toFixed(1)} °C`;
        out("cool_wb").textContent = `wet-bulb ${j.cool_roof.t_wb_in_c.toFixed(1)} °C`;
        out("relief").textContent = `−${j.relief_t_in_c.toFixed(1)} °C`;
        out("verdict").textContent = j.today.t_wb_in_c >= 32 && j.cool_roof.t_wb_in_c < 32
          ? "cooler indoors, and the room drops below the 32 °C wet-bulb line"
          : j.today.t_wb_in_c >= 32 ? "cooler indoors; wet-bulb stays high because the air outside is humid" : "cooler indoors";
        out("outdoor").textContent = `Outside: ${(+v.t_amb).toFixed(1)} °C air, ${j.outdoor_wet_bulb_c.toFixed(1)} °C wet-bulb. Roof reflectance ${j.today.albedo} today, ${j.cool_roof.albedo} coated.`;
      } catch (e) {
        if (e.name !== "AbortError") out("outdoor").textContent = "The model could not be reached. Try again in a moment.";
      } finally { box.classList.remove("is-loading"); }
    }
    box.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(run, 120); });
    new IntersectionObserver((entries, obs) => { if (entries[0].isIntersecting) { obs.disconnect(); run(); } }, { rootMargin: "300px 0px" }).observe(box);
  })();
})();
