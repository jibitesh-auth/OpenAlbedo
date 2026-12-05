/* OpenAlbedo Explorer
   Search a place -> analyse the visible area -> ranked buildings -> building detail -> export.
   Data: POST /api/v1/explore/area (GeoJSON), GET /api/v1/explore/suggest. */
(() => {
  "use strict";

  const root = document.querySelector("[data-explorer]");
  if (!root || typeof maplibregl === "undefined") return;
  const $ = (sel) => root.querySelector(sel);

  const DEFAULT_CENTER = [85.8245, 20.2961]; // Bhubaneswar
  const MIN_ZOOM_TO_RUN = 14.5;
  const MAX_BUILDINGS = 400; // open demo; Deep Explorer runs up to 2,000
  const SAMPLE = { center: [85.8338, 20.2384], zoom: 16.4 }; // Old Town, Bhubaneswar
  const LIST_LIMIT = 100;

  const ui = {
    q: $("[data-ex-q]"), suggest: $("[data-ex-suggest]"), form: $("[data-ex-search]"),
    start: $("[data-ex-start]"), run: $("[data-ex-run]"), status: $("[data-ex-status]"),
    tamb: $("[data-ex-tamb]"), rh: $("[data-ex-rh]"), climate: $("[data-ex-climate]"), climateNote: $("[data-ex-climate-note]"),
    results: $("[data-ex-results]"), n: $("[data-ex-n]"), avg: $("[data-ex-avg]"),
    danger: $("[data-ex-danger]"), relief: $("[data-ex-relief]"),
    legend: $("[data-ex-legend]"), list: $("[data-ex-list]"), meta: $("[data-ex-meta]"),
    detail: $("[data-ex-detail]"), back: $("[data-ex-back]"), toast: $("[data-ex-toast]"),
  };

  const state = { data: null, mode: "heat", selected: null, stops: null, running: false };

  /* ---------- helpers ---------- */
  const fmt = (v, d = 1) => (v === null || v === undefined || Number.isNaN(+v) ? "—" : (+v).toFixed(d));
  const mean = (xs) => (xs.length ? xs.reduce((a, b) => a + b, 0) / xs.length : NaN);
  const quantile = (sorted, q) => sorted[Math.min(sorted.length - 1, Math.max(0, Math.round(q * (sorted.length - 1))))];
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
  function toast(msg, ms = 3200) {
    ui.toast.textContent = msg; ui.toast.hidden = false;
    clearTimeout(toast.t); toast.t = setTimeout(() => { ui.toast.hidden = true; }, ms);
  }
  function centroid(geom) {
    const ring = geom.type === "Polygon" ? geom.coordinates[0] : geom.type === "MultiPolygon" ? geom.coordinates[0][0] : null;
    if (!ring || !ring.length) return [NaN, NaN];
    let x = 0, y = 0;
    ring.forEach((c) => { x += c[0]; y += c[1]; });
    return [x / ring.length, y / ring.length];
  }
  // Unnamed footprints get a plain description from what we know: kind, size, roof.
  const ROOF_WORD = {
    "Corrugated Industrial Metal": "Metal roof", "Reinforced Concrete Slab": "Concrete roof",
    "Clay / Terracotta Tile": "Tile roof", "High-Albedo / Cool Membrane": "Reflective roof",
    "Green / Vegetated Roof": "Green roof", "Solar PV Array / Photovoltaic": "Solar panels",
  };
  const roofWord = (p) => ROOF_WORD[p.material] || "Roof type unknown";
  function kindOf(p) {
    const a = +p.area_m2 || 0, h = +p.height_m || 0;
    switch (p.typology) {
      case "School/Hospital": return "School or hospital";
      case "Commercial/Office": return a > 1500 ? "Large commercial building" : "Shop or office";
      case "Industrial": return a > 600 ? "Factory or warehouse" : "Shed or workshop";
      case "Slum/Informal": return "Informal home";
      default: return a < 20 ? "Small structure" : h >= 10 || a > 400 ? "Apartment building" : "House";
    }
  }
  function displayName(p) {
    const n = String(p.name || "").trim();
    if (n && !/^(Overture|OSM)\s/i.test(n)) return n;
    const a = Math.round(+p.area_m2 || 0);
    return a ? `${kindOf(p)}, ${a.toLocaleString()} m²` : kindOf(p);
  }

  // Advice category drives the "Advice" colour mode.
  function adviceOf(p) {
    if (p.is_canyon_gated || p.is_paint_blocked) return "excluded";
    const a = String(p.action_type || "");
    if (/Credit|Maintenance/i.test(a)) return "none";
    return "coat";
  }
  const ADVICE = {
    coat: { label: "Reflective coating recommended", short: "Coat it", color: "#e4572e" },
    none: { label: "No change needed", short: "Leave it", color: "#0f9b8a" },
    excluded: { label: "Excluded (narrow street or protected roof)", short: "Excluded", color: "#9aa0a8" },
  };

  /* ---------- map ---------- */
  const params = new URLSearchParams(location.search);
  const pLat = parseFloat(params.get("lat")), pLon = parseFloat(params.get("lon"));
  const deepLink = Number.isFinite(pLat) && Number.isFinite(pLon);

  const map = new maplibregl.Map({
    container: "ex-map",
    style: "https://tiles.openfreemap.org/styles/positron",
    center: deepLink ? [pLon, pLat] : DEFAULT_CENTER,
    zoom: deepLink ? 17 : 15.2,
    attributionControl: { compact: true },
    canvasContextAttributes: { preserveDrawingBuffer: true }, // lets the map appear in Print
  });
  window._oaExplorerMap = map; // diagnostics only
  // Our own world map (streets, buildings, places) from Hugging Face; the overview style
  // only shows where no region covers the screen.
  if (window.OpenAlbedoMaps) { try { map.openalbedo = OpenAlbedoMaps.attach(map); } catch (_) { /* overview stays */ } }
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-right");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-right");

  // Satellite view: Esri World Imagery under the buildings, so you can see the real roofs.
  class SatelliteToggle {
    onAdd(m) {
      this.box = document.createElement("div");
      this.box.className = "maplibregl-ctrl maplibregl-ctrl-group ex-sat";
      const b = document.createElement("button");
      b.type = "button"; b.textContent = "Satellite"; b.setAttribute("aria-pressed", "false");
      b.addEventListener("click", () => {
        const on = !m.getLayer("ex-sat");
        if (on) {
          if (!m.getSource("ex-sat")) {
            m.addSource("ex-sat", {
              type: "raster", tileSize: 256, maxzoom: 19,
              tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
              attribution: "Imagery © Esri, Maxar, Earthstar Geographics and the GIS User Community",
            });
          }
          m.addLayer({ id: "ex-sat", type: "raster", source: "ex-sat" }, m.getLayer("ex-b-fill") ? "ex-b-fill" : undefined);
        } else {
          m.removeLayer("ex-sat");
        }
        b.setAttribute("aria-pressed", String(on));
      });
      this.box.append(b);
      return this.box;
    }
    onRemove() { this.box.remove(); }
  }
  map.addControl(new SatelliteToggle(), "top-right");

  map.on("load", () => {
    map.addSource("ex-b", { type: "geojson", data: { type: "FeatureCollection", features: [] }, promoteId: "building_id" });
    map.addLayer({
      id: "ex-b-fill", type: "fill-extrusion", source: "ex-b",
      paint: {
        "fill-extrusion-color": "#cccccc",
        "fill-extrusion-height": ["coalesce", ["get", "height_m"], 6],
        "fill-extrusion-opacity": 0.92,
      },
    });
    // Selection cap sits on the roof (a ground outline drifts off a tilted 3D building).
    const ROOF = ["coalesce", ["get", "height_m"], 6];
    map.addLayer({
      id: "ex-b-sel", type: "fill-extrusion", source: "ex-b", filter: ["==", ["to-string", ["get", "building_id"]], ""],
      paint: { "fill-extrusion-color": "#0d0f12", "fill-extrusion-base": ROOF, "fill-extrusion-height": ["+", ROOF, 0.9], "fill-extrusion-opacity": 0.92 },
    });
    map.on("click", "ex-b-fill", (e) => { const f = e.features && e.features[0]; if (f) openDetail(f.properties.building_id, false); });
    map.on("mouseenter", "ex-b-fill", () => { map.getCanvas().style.cursor = "pointer"; });
    map.on("mouseleave", "ex-b-fill", () => { map.getCanvas().style.cursor = ""; });
    updateRunState();
    if (deepLink) analyse();
  });
  map.on("moveend", updateRunState);

  function updateRunState() {
    if (state.running) return;
    const ok = map.getZoom() >= MIN_ZOOM_TO_RUN;
    ui.run.disabled = !ok;
    ui.status.textContent = ok ? "" : "Zoom in to a neighbourhood to analyse it.";
  }

  /* ---------- analysis ---------- */
  const THINK_STAGES = ["Reading five years of local weather", "Finding every building in view", "Calibrating roofs against Sentinel-2", "Working out the heat in every room", "Ranking the roofs"];
  async function analyse() {
    if (state.running) return;
    const b = map.getBounds();
    state.running = true; ui.run.disabled = true;
    ui.run.textContent = "Analysing…";
    const think = window.OAThink ? OAThink.start(document.getElementById("ex-map"), THINK_STAGES) : null;
    const local = await localAfternoon(map.getCenter());
    const body = {
      min_lon: b.getWest(), min_lat: b.getSouth(), max_lon: b.getEast(), max_lat: b.getNorth(),
      t_amb: clampNum(ui.tamb.value, 20, 55, 41.5), rh_amb: clampNum(ui.rh.value, 5, 100, 55),
      max_buildings: MAX_BUILDINGS, use_live_sentinel2: true,
    };
    if (local) Object.assign(body, { i_solar: local.i_solar, day_of_year: local.day_of_year });
    ui.status.textContent = "This can take up to a minute.";
    try {
      const res = await fetch("/api/v1/explore/area", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      if (!res.ok) {
        let msg = `The analysis failed (${res.status}).`;
        try { const j = await res.json(); if (j.detail) msg = typeof j.detail === "string" ? j.detail : msg; } catch (_) { /* keep default */ }
        throw new Error(msg);
      }
      const gj = await res.json();
      const feats = (gj.features || []).filter((f) => f && f.properties && f.geometry);
      if (!feats.length) { ui.status.textContent = "No buildings were found here. Try another area."; return; }
      state.data = { features: feats, meta: gj.meta || {}, conditions: { t: body.t_amb, rh: body.rh_amb }, bbox: [body.min_lon, body.min_lat, body.max_lon, body.max_lat] };
      ui.status.textContent = "";
      showResults();
    } catch (err) {
      ui.status.textContent = err && err.message ? err.message : "The analysis failed. Check your connection and try again.";
    } finally {
      if (think) think.stop();
      state.running = false; ui.run.textContent = "Analyse this area"; updateRunState();
    }
  }
  /* Local design afternoon (ERA5, 2021-2025). Fills the inputs unless the user chose their own values. */
  async function localAfternoon(c) {
    if (!ui.climate || ui.climate.value === "custom") return null;
    ui.status.textContent = "Reading five years of local weather…";
    try {
      const res = await fetch(`/api/v1/explore/climate?lat=${c.lat.toFixed(3)}&lon=${c.lng.toFixed(3)}`);
      if (!res.ok) throw new Error();
      const d = await res.json();
      const s = d[ui.climate.value];
      ui.tamb.value = s.t_amb; ui.rh.value = s.rh_amb;
      ui.climateNote.textContent = `${ui.climate.value === "humid" ? "Most humid" : "Hottest"} afternoons here: ${s.t_amb} °C at ${s.rh_amb}% humidity (outdoor wet-bulb ${s.wet_bulb} °C). About ${Math.round(d.danger_days_per_year)} days a year pass a 32 °C wet-bulb.`;
      return s;
    } catch (_) {
      ui.climateNote.textContent = "Local weather is not available right now, so typical heatwave values are used.";
      return null;
    }
  }
  if (ui.climate) ui.climate.addEventListener("change", () => {
    const own = ui.climate.value === "custom";
    ui.tamb.readOnly = !own; ui.rh.readOnly = !own;
  });
  if (ui.climate) { ui.tamb.readOnly = true; ui.rh.readOnly = true; }
  function clampNum(v, lo, hi, dflt) { const n = parseFloat(v); return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : dflt; }

  function showResults() {
    const fs = state.data.features;
    const tin = fs.map((f) => +f.properties.t_in_base).filter(Number.isFinite).sort((a, b) => a - b);
    // One fixed scale for every place, so a colour always means the same room temperature.
    state.stops = [28, 36, 44];

    ui.n.textContent = fs.length.toLocaleString();
    ui.avg.textContent = `${fmt(mean(tin))} °C`;
    ui.danger.textContent = fs.filter((f) => f.properties.exceedance_base).length.toLocaleString();
    const rel = fs.filter((f) => adviceOf(f.properties) === "coat").map((f) => +f.properties.relief_t_in).filter(Number.isFinite);
    ui.relief.textContent = rel.length ? `−${fmt(mean(rel))} °C` : "—";

    const src = state.data.meta.source || "";
    const capped = state.data.meta.capped || fs.length >= MAX_BUILDINGS
      ? ` Showing a sample of ${fs.length.toLocaleString()} buildings. Zoom in, or use Deep Explorer for up to 2,000.` : "";
    ui.meta.textContent = `Weather: ${state.data.conditions.t} °C, ${state.data.conditions.rh}% humidity. Buildings: ${src.replace(/_/g, " ")}.${capped}`;

    map.getSource("ex-b").setData({ type: "FeatureCollection", features: fs });
    renderList();
    setMode(state.mode);
    show("results");
  }

  function renderList() {
    const fs = [...state.data.features].sort((a, b) => (+b.properties.t_in_base) - (+a.properties.t_in_base)).slice(0, LIST_LIMIT);
    ui.list.replaceChildren(...fs.map((f, i) => {
      const p = f.properties;
      const li = el("li");
      const btn = el("button", "ex-item"); btn.type = "button";
      btn.append(el("span", "ex-rank", String(i + 1)));
      const mid = el("span", "ex-item-mid");
      mid.append(el("b", "", displayName(p)), el("small", "", `${roofWord(p)} · ${ADVICE[adviceOf(p)].short}`));
      btn.append(mid, el("span", "ex-item-t", fmt(p.t_in_base)));
      btn.addEventListener("click", () => openDetail(p.building_id, true));
      li.append(btn);
      return li;
    }));
  }

  /* ---------- colouring ---------- */
  function setMode(mode) {
    state.mode = mode;
    root.querySelectorAll("[data-ex-mode]").forEach((b) => b.classList.toggle("is-active", b.dataset.exMode === mode));
    if (!state.data || !map.getLayer("ex-b-fill")) return;
    let expr; const legend = [];
    if (mode === "heat") {
      const [lo, mid, hi] = state.stops;
      expr = ["interpolate", ["linear"], ["get", "t_in_base"], lo, "#ffd470", mid, "#f2601d", hi, "#7a1408"];
      legend.push(["ramp", "linear-gradient(90deg,#ffd470,#f2601d,#7a1408)", `${fmt(lo)} °C`, `${fmt(hi)} °C`]);
    } else if (mode === "albedo") {
      expr = ["interpolate", ["linear"], ["get", "albedo_base"], 0.1, "#1f2933", 0.3, "#7b8794", 0.6, "#d9e2ec", 0.8, "#ffffff"];
      legend.push(["ramp", "linear-gradient(90deg,#1f2933,#7b8794,#d9e2ec,#ffffff)", "0.1 absorbs", "0.8 reflects"]);
    } else {
      expr = ["case",
        ["any", ["==", ["get", "is_canyon_gated"], true], ["==", ["get", "is_paint_blocked"], true]], ADVICE.excluded.color,
        ["in", "Credit", ["get", "action_type"]], ADVICE.none.color,
        ["in", "Maintenance", ["get", "action_type"]], ADVICE.none.color,
        ADVICE.coat.color];
      Object.values(ADVICE).forEach((a) => legend.push(["swatch", a.color, a.label]));
    }
    map.setPaintProperty("ex-b-fill", "fill-extrusion-color", expr);
    ui.legend.replaceChildren(...legend.map((l) => {
      const row = el("div", l[0] === "ramp" ? "ex-ramp" : "ex-swatch");
      if (l[0] === "ramp") { const bar = el("i"); bar.style.background = l[1]; row.append(el("span", "", l[2]), bar, el("span", "", l[3])); }
      else { const dot = el("i"); dot.style.background = l[1]; row.append(dot, el("span", "", l[2])); }
      return row;
    }));
  }
  root.querySelectorAll("[data-ex-mode]").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.exMode)));

  function markSelected(id) {
    if (map.getLayer("ex-b-sel")) map.setFilter("ex-b-sel", ["==", ["to-string", ["get", "building_id"]], id == null ? "" : String(id)]);
  }

  /* ---------- detail ---------- */
  function openDetail(id, fly) {
    if (!state.data) return;
    const f = state.data.features.find((x) => x.properties.building_id === id);
    if (!f) return;
    const p = f.properties;
    if (state.selected) map.setFeatureState({ source: "ex-b", id: state.selected }, { sel: false });
    state.selected = id;
    map.setFeatureState({ source: "ex-b", id }, { sel: true });
    markSelected(id);
    if (fly) { const c = centroid(f.geometry); if (Number.isFinite(c[0])) map.easeTo({ center: c, zoom: Math.max(map.getZoom(), 17.2), duration: 600 }); }

    $("[data-ex-d-name]").textContent = displayName(p);
    $("[data-ex-d-sub]").textContent = `${roofWord(p)}${p.material_tagged ? "" : " (assumed)"} · ${Math.max(1, Math.round((+p.height_m || 3) / 3.1))} floor${Math.round((+p.height_m || 3) / 3.1) > 1 ? "s" : ""}`;
    $("[data-ex-d-tin]").textContent = `${fmt(p.t_in_base)} °C`;
    $("[data-ex-d-twb]").textContent = `Wet-bulb ${fmt(p.t_wb_base)} °C`;
    const cat = adviceOf(p);
    $("[data-ex-d-tin2]").textContent = cat === "coat" ? `${fmt(p.t_in_cool)} °C` : "—";
    $("[data-ex-d-twb2]").textContent = cat === "coat" ? `Wet-bulb ${fmt(p.t_wb_cool)} °C` : "Not recommended here";
    $("[data-ex-d-troof]").textContent = `${fmt(p.t_roof_base)} °C`;
    $("[data-ex-d-air]").textContent = `${fmt(p.air_heat_base_kw, 0)} kW into the street air`;
    $("[data-ex-d-troof2]").textContent = cat === "coat" ? `${fmt(p.t_roof_cool)} °C` : "—";
    $("[data-ex-d-air2]").textContent = cat === "coat" ? `${fmt(p.air_heat_cool_kw, 0)} kW into the street air` : "Not recommended here";
    // Roof type assumed: show what the room would be if it were metal sheet instead.
    const range = $("[data-ex-d-range]");
    range.hidden = !Number.isFinite(+p.t_in_base_alt);
    if (!range.hidden) {
      const night = Number.isFinite(+p.t_night_min_base_alt) ? `, and ${fmt(p.t_night_min_base_alt)} °C at night instead of ${fmt(p.t_night_min_base)} °C` : "";
      const cool = cat === "coat" ? ` A reflective roof would bring it to ${fmt(p.t_in_cool_alt)} °C.` : "";
      $("[data-ex-d-range-text]").textContent =
        `If it is metal sheet, the room reaches about ${fmt(p.t_in_base_alt)} °C at its hottest (wet-bulb ${fmt(p.t_wb_base_alt)} °C)${night}.${cool}`;
    }

    const spell = (state.data.meta || {}).heat_spell;
    const doseBox = $("[data-ex-d-dose]");
    doseBox.hidden = !(spell && Number.isFinite(+p.dose_base));
    if (!doseBox.hidden) {
      const when = new Date(spell.start + "T00:00:00").toLocaleDateString(undefined, { day: "numeric", month: "long", year: "numeric" });
      $("[data-ex-d-dose-title]").textContent = `Through the worst heatwave here, from ${when}`;
      $("[data-ex-d-dose1]").textContent = `${fmt(p.dose_base, 0)} °C·h`;
      $("[data-ex-d-night1]").textContent = `Coolest at night ${fmt(p.t_night_min_base)} °C`;
      $("[data-ex-d-dose2]").textContent = cat === "coat" ? `${fmt(p.dose_cool, 0)} °C·h` : "—";
      $("[data-ex-d-night2]").textContent = cat === "coat" ? `Coolest at night ${fmt(p.t_night_min_cool)} °C` : "Not recommended here";
    }

    const facts = [
      ["Roof reflectance", `${fmt(p.albedo_base, 2)}${cat === "coat" ? ` → ${fmt(p.albedo_cool, 2)}` : ""}`],
      ["Roof area", `${fmt(p.area_m2, 0)} m²`],
      ["Height", `${fmt(p.height_m, 1)} m`],
      ["Open sky (0–1)", fmt(p.svf, 2)],
      ["Power saved, if air-conditioned", Number.isFinite(+p.kwh_saved_if_ac) && cat === "coat" ? `${fmt(p.kwh_saved_if_ac, 0)} kWh a year` : "—"],
      ["Payback, if air-conditioned", Number.isFinite(+p.payback_years) && +p.payback_years < 90 && cat === "coat" ? `${fmt(p.payback_years, 1)} years` : "—"],
      ["Reflectance source", p.albedo_source || "—"],
      ["Confidence", p.confidence_label ? `${p.confidence_label[0].toUpperCase()}${p.confidence_label.slice(1)} (${fmt(p.confidence, 2)})` : "—"],
    ];
    $("[data-ex-d-facts]").replaceChildren(...facts.flatMap(([k, v]) => [el("dt", "", k), el("dd", "", v)]));
    $("[data-ex-d-advice]").textContent = cat === "coat" ? (p.recommended_intervention || "Reflective roof coating") : ADVICE[cat].label;
    $("[data-ex-d-why]").textContent = p.action_rationale || "";
    const rep = $("[data-ex-report]");
    if (rep) { rep.open = false; $("[data-ex-report-form]").reset(); rep.querySelector("button").disabled = false; $("[data-ex-report-status]").textContent = "Sent without your name. Reviewed before it improves the map."; }
    show("detail");
  }
  /* ---------- roof report: someone who knows the roof corrects the model ---------- */
  $("[data-ex-d-range-report]").addEventListener("click", () => {
    const rep = $("[data-ex-report]");
    rep.open = true;
    rep.scrollIntoView({ behavior: "smooth", block: "center" });
    $("[data-ex-report-type]").focus();
  });
  const repForm = $("[data-ex-report-form]");
  if (repForm) repForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    const st = $("[data-ex-report-status]");
    const f = state.data && state.data.features.find((x) => x.properties.building_id === state.selected);
    const type = $("[data-ex-report-type]").value;
    if (!f || !type) return;
    const c = centroid(f.geometry);
    st.textContent = "Sending…";
    try {
      const r = await fetch("/api/v1/feedback/roof", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lon: c[0], lat: c[1], reported_material: type, model_material: f.properties.material || "",
          model_albedo: Number.isFinite(+f.properties.albedo_base) ? +f.properties.albedo_base : null, note: $("[data-ex-report-note]").value.trim() }),
      });
      st.textContent = r.ok ? "Thank you. Your report will be reviewed." : "Could not send right now. Please try again later.";
      if (r.ok) repForm.querySelector("button").disabled = true;
    } catch (_) { st.textContent = "Could not send right now. Please try again later."; }
  });
  ui.back.addEventListener("click", () => {
    if (state.selected) map.setFeatureState({ source: "ex-b", id: state.selected }, { sel: false });
    state.selected = null; markSelected(null); show("results");
  });

  function show(which) {
    ui.results.hidden = which !== "results";
    ui.detail.hidden = which !== "detail";
    ui.start.hidden = which === "detail";
  }

  /* ---------- hand-off to Deep Explorer ---------- */
  const deepCta = $("[data-ex-deep]");
  function syncDeepCta() {
    const c = map.getCenter();
    const next = `/explorer/deep?lat=${c.lat.toFixed(5)}&lon=${c.lng.toFixed(5)}`;
    deepCta.href = deepCta.textContent.includes("account") ? `/signup?next=${encodeURIComponent(next)}` : next;
  }
  map.on("moveend", syncDeepCta);
  syncDeepCta();
  document.querySelectorAll("[data-ex-sample]").forEach((btn) => btn.addEventListener("click", () => {
    const [lon, lat] = btn.dataset.exSample.split(",").map(Number);
    map.once("moveend", () => analyse());
    map.flyTo({ center: [lon, lat], zoom: SAMPLE.zoom, duration: 1400 });
  }));

  /* ---------- search ---------- */
  let sugTimer, sugAbort, sugItems = [], sugIndex = -1;
  ui.q.addEventListener("input", () => {
    clearTimeout(sugTimer);
    const q = ui.q.value.trim();
    if (q.length < 2) { closeSuggest(); return; }
    sugTimer = setTimeout(() => fetchSuggest(q), 220);
  });
  async function fetchSuggest(q) {
    if (sugAbort) sugAbort.abort();
    sugAbort = new AbortController();
    const c = map.getCenter();
    try {
      const r = await fetch(`/api/v1/explore/suggest?q=${encodeURIComponent(q)}&limit=6&lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`, { signal: sugAbort.signal });
      const j = await r.json();
      sugItems = (j.suggestions || []).filter((s) => Number.isFinite(+s.lat) && Number.isFinite(+s.lon));
      renderSuggest();
    } catch (e) { if (e.name !== "AbortError") closeSuggest(); }
  }
  function renderSuggest() {
    sugIndex = -1;
    if (!sugItems.length) { closeSuggest(); return; }
    ui.suggest.replaceChildren(...sugItems.map((s, i) => {
      const li = el("li", "", s.display_name || s.name); li.setAttribute("role", "option"); li.id = `ex-sug-${i}`;
      li.addEventListener("mousedown", (e) => { e.preventDefault(); pick(i); });
      return li;
    }));
    ui.suggest.hidden = false; ui.q.setAttribute("aria-expanded", "true");
  }
  function closeSuggest() { ui.suggest.hidden = true; ui.q.setAttribute("aria-expanded", "false"); sugItems = []; }
  function pick(i) {
    const s = sugItems[i]; if (!s) return;
    ui.q.value = s.name || s.display_name || ui.q.value;
    closeSuggest();
    map.flyTo({ center: [+s.lon, +s.lat], zoom: 16, duration: 1200 });
  }
  ui.q.addEventListener("keydown", (e) => {
    if (ui.suggest.hidden) return;
    const items = [...ui.suggest.children];
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      sugIndex = (sugIndex + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      items.forEach((n, i) => n.classList.toggle("is-on", i === sugIndex));
      ui.q.setAttribute("aria-activedescendant", items[sugIndex].id);
    } else if (e.key === "Escape") closeSuggest();
  });
  ui.form.addEventListener("submit", (e) => { e.preventDefault(); if (sugItems.length) pick(Math.max(sugIndex, 0)); });
  ui.q.addEventListener("blur", () => setTimeout(closeSuggest, 120));

  ui.run.addEventListener("click", analyse);
})();
