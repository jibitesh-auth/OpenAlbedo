/* OpenAlbedo Deep Explorer
   1 Area: analyse the visible area (POST /api/v1/explore/area, up to 2,000 roofs)
   2 Buildings: ranked, filterable table linked to the 3D map; per-roof decisions and notes
   3 Plan: budget plan (POST /api/v1/workspace/plan), spend/benefit curve, exports
   Projects are saved privately via /api/v1/workspace/projects. */
(() => {
  "use strict";

  const root = document.querySelector("[data-deep-app]");
  if (!root || typeof maplibregl === "undefined") return;
  const $ = (s, r = document) => r.querySelector(s);
  const $$ = (s, r = document) => [...r.querySelectorAll(s)];

  const DEFAULT_CENTER = [85.8245, 20.2961];
  const MIN_ZOOM_TO_RUN = 14;
  const TABLE_LIMIT = 400;
  const HEAT_RISK_WB = 32;
  // Mirrors openalbedo/engine/workspace.py FLOOR_AREA_PER_PERSON_M2 (top-floor occupants).
  const AREA_PER_PERSON = { "Slum/Informal": 6, Residential: 12, "Commercial/Office": 15, Industrial: 40, Institutional: 10 };
  const STATUS_LABEL = { "": "None", include: "Shortlist", exclude: "Exclude", visited: "Surveyed", done: "Coated" };

  const state = {
    project: null,            // {project_id, name}
    features: [],             // GeoJSON features from the analysis
    byId: new Map(),
    meta: {}, conditions: null, bbox: null,
    ann: {},                  // building_id -> {status, note}
    plan: null, summary: null,
    planIds: new Set(),
    mode: "t_in_base", scenario: false, base: "map",
    selected: null, running: false,
    dirty: false, resultsDirty: false,
  };

  /* ---------- small helpers ---------- */
  const fmt = (v, d = 1) => (v === null || v === undefined || v === "" || !Number.isFinite(+v) ? "—" : (+v).toLocaleString(undefined, { minimumFractionDigits: d, maximumFractionDigits: d }));
  const int = (v) => fmt(v, 0);
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined) n.textContent = text; return n; };
  const clamp = (v, lo, hi, d) => { const n = parseFloat(v); return Number.isFinite(n) ? Math.min(hi, Math.max(lo, n)) : d; };
  const toastEl = $("[data-dx-toast]");
  function toast(msg, ms = 3200) { toastEl.textContent = msg; toastEl.hidden = false; clearTimeout(toast.t); toast.t = setTimeout(() => { toastEl.hidden = true; }, ms); }
  const money = (v) => {
    if (!Number.isFinite(+v)) return "—";
    const cur = $("[data-dx-cur]").value;
    return new Intl.NumberFormat(cur === "INR" ? "en-IN" : "en-US", { style: "currency", currency: cur, maximumFractionDigits: 0 }).format(+v);
  };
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
  function nameOf(p) {
    const n = String(p.name || "").trim();
    if (n && !/^(Overture|OSM)\s/i.test(n)) return n;
    const a = Math.round(+p.area_m2 || 0);
    return a ? `${kindOf(p)}, ${a.toLocaleString()} m²` : kindOf(p);
  }
  const occupantsOf = (p) => Math.max(1, Math.min(400, Math.round((+p.area_m2 || 0) / (AREA_PER_PERSON[p.typology] || 12))));
  const unsuitable = (p) => !!(p.is_canyon_gated || p.is_paint_blocked);
  const excluded = (p) => unsuitable(p) || (state.ann[p.building_id] || {}).status === "exclude";
  function centroid(g) {
    const ring = g.type === "Polygon" ? g.coordinates[0] : g.type === "MultiPolygon" ? g.coordinates[0][0] : null;
    if (!ring || !ring.length) return [NaN, NaN];
    let x = 0, y = 0; ring.forEach((c) => { x += c[0]; y += c[1]; });
    return [x / ring.length, y / ring.length];
  }
  async function api(url, opts = {}) {
    const res = await fetch(url, { credentials: "same-origin", headers: { "Content-Type": "application/json" }, ...opts });
    if (res.status === 401) { location.href = `/signin?next=${encodeURIComponent(location.pathname + location.search)}`; throw new Error("Signed out"); }
    if (!res.ok) {
      let msg = `Request failed (${res.status}).`;
      try { const j = await res.json(); if (typeof j.detail === "string") msg = j.detail; else if (Array.isArray(j.detail) && j.detail[0]) msg = j.detail[0].msg; } catch (_) { /* keep */ }
      throw new Error(msg);
    }
    return res.status === 204 ? null : res.json();
  }

  /* ---------- tabs ---------- */
  function goTab(name) {
    $$("[data-dx-tab]").forEach((b) => { const on = b.dataset.dxTab === name; b.classList.toggle("is-on", on); b.setAttribute("aria-selected", String(on)); });
    $$("[data-dx-pane]").forEach((p) => { p.hidden = p.dataset.dxPane !== name; });
    if (name === "buildings") renderTable();
  }
  $$("[data-dx-tab]").forEach((b) => b.addEventListener("click", () => goTab(b.dataset.dxTab)));
  $$("[data-dx-goto]").forEach((b) => b.addEventListener("click", () => goTab(b.dataset.dxGoto)));
  function enableTabs(on) { $$("[data-dx-tab]").forEach((b) => { if (b.dataset.dxTab !== "area") b.disabled = !on; }); }

  /* ---------- map ---------- */
  const map = new maplibregl.Map({
    container: "dx-map",
    style: "https://tiles.openfreemap.org/styles/positron",
    center: DEFAULT_CENTER, zoom: 15.3, pitch: 45, bearing: -12,
    attributionControl: { compact: true },
    canvasContextAttributes: { preserveDrawingBuffer: true },
  });
  window._oaDeepMap = map; // diagnostics only
  // Our own world map (streets, buildings, places) from Hugging Face; the overview style
  // only shows where no region covers the screen.
  if (window.OpenAlbedoMaps) { try { map.openalbedo = OpenAlbedoMaps.attach(map); } catch (_) { /* overview stays */ } }
  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-right");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-right");

  const mapReady = new Promise((resolve) => map.on("load", resolve));
  map.on("load", () => {
    const firstSymbol = (map.getStyle().layers || []).find((l) => l.type === "symbol");
    map.addSource("sat", {
      type: "raster", tileSize: 256, maxzoom: 19,
      tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
      attribution: "Imagery © Esri, Maxar, Earthstar Geographics",
    });
    map.addLayer({ id: "sat", type: "raster", source: "sat", layout: { visibility: "none" } }, firstSymbol && firstSymbol.id);
    map.addSource("dx-b", { type: "geojson", data: { type: "FeatureCollection", features: [] }, promoteId: "building_id" });
    map.addLayer({
      id: "dx-b-fill", type: "fill-extrusion", source: "dx-b",
      paint: { "fill-extrusion-color": "#cccccc", "fill-extrusion-height": ["coalesce", ["get", "height_m"], 6], "fill-extrusion-opacity": 0.94 },
    });
    // Markers sit ON the roof, not on the ground: a ground-level outline lands on
    // the street beside a 3D building when the map is tilted.
    const ROOF = ["coalesce", ["get", "height_m"], 6];
    map.addLayer({
      id: "dx-b-noted", type: "fill-extrusion", source: "dx-b", filter: ["in", ["to-string", ["get", "building_id"]], ["literal", []]],
      paint: { "fill-extrusion-color": "#1252cf", "fill-extrusion-base": ROOF, "fill-extrusion-height": ["+", ROOF, 0.35], "fill-extrusion-opacity": 0.95 },
    });
    map.addLayer({
      id: "dx-b-sel", type: "fill-extrusion", source: "dx-b", filter: ["==", ["to-string", ["get", "building_id"]], ""],
      paint: { "fill-extrusion-color": "#0d0f12", "fill-extrusion-base": ROOF, "fill-extrusion-height": ["+", ROOF, 0.9], "fill-extrusion-opacity": 0.92 },
    });
    map.on("click", "dx-b-fill", (e) => { const f = e.features && e.features[0]; if (f) select(f.properties.building_id, false); });
    map.on("mouseenter", "dx-b-fill", () => { map.getCanvas().style.cursor = "pointer"; });
    map.on("mouseleave", "dx-b-fill", () => { map.getCanvas().style.cursor = ""; });
    updateRunState();
  });
  map.on("moveend", updateRunState);

  function updateRunState() {
    if (state.running) return;
    const ok = map.getZoom() >= MIN_ZOOM_TO_RUN;
    $("[data-dx-run]").disabled = !ok;
    $("[data-dx-status]").textContent = ok ? "" : "Zoom in to a neighbourhood to analyse it.";
  }

  $$("[data-dx-base]").forEach((b) => b.addEventListener("click", () => {
    state.base = b.dataset.dxBase;
    $$("[data-dx-base]").forEach((x) => x.classList.toggle("is-on", x === b));
    if (map.getLayer("sat")) map.setLayoutProperty("sat", "visibility", state.base === "sat" ? "visible" : "none");
  }));

  /* ---------- local design afternoon (ERA5, 2021-2025) ---------- */
  const climateSel = $("[data-dx-climate]");
  const lockInputs = () => { const own = climateSel.value === "custom"; $("[data-dx-tamb]").readOnly = !own; $("[data-dx-rh]").readOnly = !own; };
  climateSel.addEventListener("change", lockInputs); lockInputs();
  async function localAfternoon(c) {
    if (climateSel.value === "custom") return null;
    const note = $("[data-dx-climate-note]");
    $("[data-dx-status]").textContent = "Reading five years of local weather…";
    try {
      const res = await fetch(`/api/v1/explore/climate?lat=${c.lat.toFixed(3)}&lon=${c.lng.toFixed(3)}`);
      if (!res.ok) throw new Error();
      const d = await res.json();
      const s = d[climateSel.value];
      $("[data-dx-tamb]").value = s.t_amb; $("[data-dx-rh]").value = s.rh_amb;
      note.textContent = `${s.t_amb} °C at ${s.rh_amb}% humidity, outdoor wet-bulb ${s.wet_bulb} °C. About ${Math.round(d.hot_days_per_year)} days a year pass 35 °C here, and ${Math.round(d.danger_days_per_year)} pass a 32 °C wet-bulb.`;
      return s;
    } catch (_) {
      note.textContent = "Local weather is not available right now, so the values above are used.";
      return null;
    }
  }

  /* ---------- analysis ---------- */
  const THINK_STAGES = ["Reading five years of local weather", "Finding every building in view", "Calibrating roofs against Sentinel-2", "Working out the heat in every room", "Ranking the roofs"];
  async function analyse() {
    if (state.running) return;
    if (state.features.length && state.dirty && !confirm("Analyse a new area? Your notes on roofs outside it will be kept, but the current results will be replaced.")) return;
    const b = map.getBounds();
    state.running = true;
    const run = $("[data-dx-run]"); run.disabled = true; run.textContent = "Analysing…";
    const think = window.OAThink ? OAThink.start(document.getElementById("dx-map"), THINK_STAGES) : null;
    const local = await localAfternoon(map.getCenter());
    const body = {
      min_lon: b.getWest(), min_lat: b.getSouth(), max_lon: b.getEast(), max_lat: b.getNorth(),
      t_amb: clamp($("[data-dx-tamb]").value, 25, 50, 41.5), rh_amb: clamp($("[data-dx-rh]").value, 10, 95, 55),
      target_albedo: clamp($("[data-dx-alb]").value, 0.4, 0.9, 0.72),
      max_buildings: parseInt($("[data-dx-max]").value, 10) || 2000, use_live_sentinel2: true,
    };
    if (local) Object.assign(body, { i_solar: local.i_solar, day_of_year: local.day_of_year });
    $("[data-dx-status]").textContent = "This can take up to a minute.";
    try {
      const gj = await api("/api/v1/explore/area", { method: "POST", body: JSON.stringify(body) });
      const feats = (gj.features || []).filter((f) => f && f.properties && f.geometry);
      if (!feats.length) { $("[data-dx-status]").textContent = "No buildings were found here. Try another area."; return; }
      setResults(feats, gj.meta || {}, { t_amb: body.t_amb, rh_amb: body.rh_amb, target_albedo: body.target_albedo, max_buildings: body.max_buildings },
        [body.min_lon, body.min_lat, body.max_lon, body.max_lat]);
      state.plan = null; state.planIds = new Set(); $("[data-dx-plan-out]").hidden = true;
      markDirty(true);
      $("[data-dx-status]").textContent = "";
      await refreshSummary();
    } catch (err) {
      $("[data-dx-status]").textContent = err.message || "The analysis failed. Check your connection and try again.";
    } finally {
      if (think) think.stop();
      state.running = false; run.textContent = "Analyse the visible area"; updateRunState();
    }
  }
  $("[data-dx-run]").addEventListener("click", analyse);

  function setResults(feats, meta, conditions, bbox) {
    feats.forEach((f) => { f.properties.occupants = occupantsOf(f.properties); });
    state.features = feats; state.meta = meta; state.conditions = conditions; state.bbox = bbox;
    state.byId = new Map(feats.map((f) => [String(f.properties.building_id), f]));
    map.getSource("dx-b").setData({ type: "FeatureCollection", features: feats });
    syncFeatureStates();
    fillMaterials();
    enableTabs(true);
    $("[data-dx-empty]").hidden = true;
    $("[data-dx-legend]").hidden = false;
    const src = String(meta.source || "").replace(/_/g, " ");
    $("[data-dx-meta]").textContent = `${conditions.t_amb} °C, ${conditions.rh_amb}% humidity, coating reflectance ${conditions.target_albedo}. Footprints: ${src}.` +
      (meta.capped ? ` Limited to ${int(meta.max_buildings)} buildings; zoom in for complete coverage.` : "") +
      " " + calibrationLine(meta);
    setMode(state.mode);
  }

  function calibrationLine(meta) {
    const cal = meta.calibration || {}; const sc = cal.scenes || [];
    const c = cal.confidence || {};
    const conf = (c.high || c.medium || c.low) ? ` Confidence: ${int(c.high || 0)} high, ${int(c.medium || 0)} medium, ${int(c.low || 0)} low.` : "";
    if (sc.length) return `Roof reflectance calibrated from ${sc.length} Sentinel-2 pass${sc.length > 1 ? "es" : ""} (latest ${String(sc[0].datetime || "").slice(0, 10)}).${conf}`;
    return `Satellite calibration was not available, so roofs use typical values for their material.${conf}`;
  }
  const CONF_RANK = { high: 3, medium: 2, low: 1 };
  const confText = (p) => p.confidence_label ? `${p.confidence_label[0].toUpperCase()}${p.confidence_label.slice(1)} (${fmt(p.confidence, 2)})` : "—";

  function bboxArea(bb) {
    if (!bb) return null;
    const lat = ((bb[1] + bb[3]) / 2) * Math.PI / 180;
    return Math.abs(bb[2] - bb[0]) * 111320 * Math.cos(lat) * Math.abs(bb[3] - bb[1]) * 110540;
  }
  const slim = () => state.features.map((f) => f.properties);

  async function refreshSummary() {
    const out = await api("/api/v1/workspace/plan", { method: "POST", body: JSON.stringify({ features: slim(), budget: 0, study_area_m2: bboxArea(state.bbox) }) });
    state.summary = out.summary;
    const s = out.summary;
    const show = {
      buildings: int(s.buildings), people_under_roofs: int(s.people_under_roofs), people_at_risk: int(s.people_at_risk),
      mean_t_in_base_c: `${fmt(s.mean_t_in_base_c)} °C`, mean_relief_t_in_c: s.mean_relief_t_in_c ? `−${fmt(s.mean_relief_t_in_c)} °C` : "—",
      excluded_buildings: int(s.excluded_buildings),
    };
    Object.entries(show).forEach(([k, v]) => { const n = $(`[data-k="${k}"]`); if (n) n.textContent = v; });
    $("[data-dx-summary]").hidden = false;
    drawHistogram();
  }

  function drawHistogram() {
    const c = $("[data-dx-hist]"); const ctx = c.getContext("2d");
    const dpr = window.devicePixelRatio || 1; const W = c.clientWidth || 320, H = 90;
    c.width = W * dpr; c.height = H * dpr; ctx.setTransform(dpr, 0, 0, dpr, 0, 0); ctx.clearRect(0, 0, W, H);
    const v = state.features.map((f) => +f.properties.t_wb_base).filter(Number.isFinite);
    if (!v.length) return;
    let lo = Math.floor(Math.min(...v)), hi = Math.ceil(Math.max(...v)); if (hi <= lo) hi = lo + 1;
    const bins = 24, counts = new Array(bins).fill(0);
    v.forEach((x) => { counts[Math.min(bins - 1, Math.floor(((x - lo) / (hi - lo)) * bins))]++; });
    const max = Math.max(...counts), bw = W / bins;
    counts.forEach((n, i) => {
      const x0 = lo + (i / bins) * (hi - lo);
      ctx.fillStyle = x0 >= HEAT_RISK_WB ? "#db3312" : "#f79a1b";
      const h = (n / max) * (H - 18);
      ctx.fillRect(i * bw + 1, H - 14 - h, bw - 2, h);
    });
    ctx.fillStyle = "#646a73"; ctx.font = "11px IBM Plex Mono, monospace";
    ctx.fillText(`${lo} °C`, 0, H - 2); const t = `${hi} °C`; ctx.fillText(t, W - ctx.measureText(t).width, H - 2);
    if (HEAT_RISK_WB > lo && HEAT_RISK_WB < hi) {
      const x = ((HEAT_RISK_WB - lo) / (hi - lo)) * W;
      ctx.strokeStyle = "#0d0f12"; ctx.setLineDash([3, 3]); ctx.beginPath(); ctx.moveTo(x, 0); ctx.lineTo(x, H - 14); ctx.stroke(); ctx.setLineDash([]);
    }
    $("[data-dx-hist-cap]").textContent = `Indoor wet-bulb, every building. Dashed line: ${HEAT_RISK_WB} °C, above which the body struggles to shed heat during light work.`;
  }

  /* ---------- colouring ---------- */
  // Fixed scales, the same in every city and every run, so a colour always means the same
  // temperature. Scaling to each run's own spread painted a 0.3 °C difference from yellow
  // to dark red. Room: 28 to 44 °C. Wet-bulb: 24 to 32 °C, where 32 is the danger line.
  const SCALE = { t_in_base: [28, 36, 44], t_wb_base: [24, 28, 32] };
  function rampStops(key) { return SCALE[key]; }
  const COOL_KEY = { t_wb_base: "t_wb_cool", t_in_base: "t_in_cool", albedo_base: "albedo_cool" };
  function valueExpr(key) {
    if (!state.scenario || !COOL_KEY[key]) return ["get", key];
    return ["case", ["any", ["==", ["get", "is_canyon_gated"], true], ["==", ["get", "is_paint_blocked"], true], ["==", ["feature-state", "st"], "exclude"]],
      ["get", key], ["get", COOL_KEY[key]]];
  }
  function setMode(mode) {
    state.mode = mode;
    $$("[data-dx-mode]").forEach((b) => b.classList.toggle("is-on", b.dataset.dxMode === mode));
    if (!state.features.length || !map.getLayer("dx-b-fill")) return;
    let expr; const legend = [];
    if (mode === "t_wb_base" || mode === "t_in_base") {
      const [lo, mid, hi] = rampStops(mode);
      expr = ["interpolate", ["linear"], valueExpr(mode), lo, "#ffd470", mid, "#f2601d", hi, "#7a1408"];
      legend.push(["ramp", "linear-gradient(90deg,#ffd470,#f2601d,#7a1408)", `${fmt(lo)} °C`, `${fmt(hi)} °C`, mode === "t_wb_base" ? "Indoor wet-bulb" : "Room temperature"]);
    } else if (mode === "albedo_base") {
      expr = ["interpolate", ["linear"], valueExpr(mode), 0.1, "#1f2933", 0.3, "#7b8794", 0.6, "#d9e2ec", 0.85, "#ffffff"];
      legend.push(["ramp", "linear-gradient(90deg,#1f2933,#7b8794,#d9e2ec,#ffffff)", "0.1 absorbs", "0.85 reflects", "Roof reflectance"]);
    } else if (mode === "advice") {
      expr = ["case",
        ["any", ["==", ["get", "is_canyon_gated"], true], ["==", ["get", "is_paint_blocked"], true]], "#9aa0a8",
        ["==", ["feature-state", "st"], "exclude"], "#646a73",
        ["any", ["in", "Credit", ["coalesce", ["get", "action_type"], ""]], ["in", "Maintenance", ["coalesce", ["get", "action_type"], ""]]], "#0f9b8a",
        "#e4572e"];
      legend.push(["sw", "#e4572e", "Coating recommended"], ["sw", "#0f9b8a", "No change needed"], ["sw", "#9aa0a8", "Not suitable (taller buildings opposite, solar or green roof)"], ["sw", "#646a73", "Excluded by you"]);
    } else {
      expr = ["case", ["boolean", ["feature-state", "plan"], false], "#1252cf",
        ["any", ["==", ["get", "is_canyon_gated"], true], ["==", ["get", "is_paint_blocked"], true], ["==", ["feature-state", "st"], "exclude"]], "#c9ccd1",
        "#e9e4da"];
      legend.push(["sw", "#1252cf", state.plan ? `In the plan (${int(state.plan.buildings_selected)})` : "In the plan (make a plan in step 3)"], ["sw", "#e9e4da", "Not chosen"], ["sw", "#c9ccd1", "Excluded"]);
    }
    map.setPaintProperty("dx-b-fill", "fill-extrusion-color", expr);
    const lg = $("[data-dx-legend]");
    lg.replaceChildren(...legend.map((l) => {
      if (l[0] === "ramp") {
        const box = el("div", "dx-lg-ramp"); box.append(el("b", "", l[4] + (state.scenario ? " · coated" : "")));
        const row = el("div"); const bar = el("i"); bar.style.background = l[1];
        row.append(el("span", "", l[2]), bar, el("span", "", l[3])); box.append(row); return box;
      }
      const row = el("div", "dx-lg-sw"); const dot = el("i"); dot.style.background = l[1]; row.append(dot, el("span", "", l[2])); return row;
    }));
  }
  $$("[data-dx-mode]").forEach((b) => b.addEventListener("click", () => setMode(b.dataset.dxMode)));
  const scenarioBtn = $("[data-dx-scenario]");
  scenarioBtn.addEventListener("click", () => {
    state.scenario = !state.scenario;
    scenarioBtn.setAttribute("aria-pressed", String(state.scenario));
    scenarioBtn.classList.toggle("is-on", state.scenario);
    setMode(state.mode);
  });

  function refreshMarkers() {
    if (!map.getLayer("dx-b-sel")) return;
    map.setFilter("dx-b-sel", ["==", ["to-string", ["get", "building_id"]], state.selected == null ? "" : String(state.selected)]);
    const noted = Object.keys(state.ann).filter((id) => { const a = state.ann[id] || {}; return a.status || a.note; });
    map.setFilter("dx-b-noted", ["in", ["to-string", ["get", "building_id"]], ["literal", noted]]);
  }
  function syncFeatureStates() {
    if (!map.getSource("dx-b")) return;
    refreshMarkers();
    state.features.forEach((f) => {
      const id = f.properties.building_id; const a = state.ann[id] || {};
      map.setFeatureState({ source: "dx-b", id }, { st: a.status || "", noted: !!(a.status || a.note), plan: state.planIds.has(String(id)), sel: state.selected === id });
    });
  }

  /* ---------- table ---------- */
  function fillMaterials() {
    const sel = $("[data-dx-filter-mat]"); const cur = sel.value;
    const mats = [...new Set(state.features.map((f) => f.properties.material).filter(Boolean))].sort();
    sel.replaceChildren(el("option", "", "Any roof"), ...mats.map((m) => { const o = el("option", "", m); o.value = m; return o; }));
    sel.firstChild.value = ""; sel.value = mats.includes(cur) ? cur : "";
  }
  function filtered() {
    const q = $("[data-dx-filter-q]").value.trim().toLowerCase();
    const show = $("[data-dx-filter-show]").value, mat = $("[data-dx-filter-mat]").value, key = $("[data-dx-sort]").value;
    const conf = $("[data-dx-filter-conf]").value;
    return state.features.filter((f) => {
      const p = f.properties; const a = state.ann[p.building_id] || {};
      if (mat && p.material !== mat) return false;
      if (conf === "high" && p.confidence_label !== "high") return false;
      if (conf === "medium" && (CONF_RANK[p.confidence_label] || 0) < 2) return false;
      if (conf === "low" && p.confidence_label !== "low") return false;
      if (q && !(`${nameOf(p)} ${p.building_id}`.toLowerCase().includes(q))) return false;
      if (show === "eligible") return !excluded(p);
      if (show === "risk") return +p.t_wb_base >= HEAT_RISK_WB;
      if (show === "excluded") return excluded(p);
      if (show === "noted") return !!(a.status || a.note);
      if (show === "plan") return state.planIds.has(String(p.building_id));
      return true;
    }).sort((x, y) => (+y.properties[key] || 0) - (+x.properties[key] || 0));
  }
  function renderTable() {
    if (!state.features.length) return;
    const rows = filtered(); const body = $("[data-dx-rows]");
    body.replaceChildren(...rows.slice(0, TABLE_LIMIT).map((f, i) => {
      const p = f.properties; const a = state.ann[p.building_id] || {};
      const tr = el("tr"); tr.tabIndex = 0; tr.dataset.id = p.building_id;
      if (state.selected === p.building_id) tr.classList.add("is-sel");
      if (excluded(p)) tr.classList.add("is-out");
      const nm = el("td"); nm.append(el("b", "", nameOf(p)));
      const sub = [roofWord(p), `${int(p.area_m2)} m²`, `${p.occupants} people`];
      if (p.confidence_label === "low") sub.push("low confidence");
      if (a.status) sub.unshift(STATUS_LABEL[a.status]);
      if (state.planIds.has(String(p.building_id))) sub.unshift("In plan");
      nm.append(el("small", "", sub.join(" · ")));
      const wb = el("td", "n" + (+p.t_wb_base >= HEAT_RISK_WB ? " is-hot" : ""), fmt(p.t_wb_base));
      tr.append(el("td", "r", String(i + 1)), nm, el("td", "n", fmt(p.t_in_base)), wb, el("td", "n is-cool", unsuitable(p) ? "—" : `−${fmt(p.relief_t_in)}`));
      tr.addEventListener("click", () => select(p.building_id, true));
      tr.addEventListener("keydown", (e) => { if (e.key === "Enter") select(p.building_id, true); });
      return tr;
    }));
    $("[data-dx-count]").textContent = rows.length > TABLE_LIMIT ? `Showing ${TABLE_LIMIT} of ${int(rows.length)}. Filter or export to see all.` : `${int(rows.length)} of ${int(state.features.length)} buildings.`;
  }
  ["[data-dx-filter-q]", "[data-dx-filter-show]", "[data-dx-filter-mat]", "[data-dx-filter-conf]", "[data-dx-sort]"].forEach((s) => $(s).addEventListener("input", renderTable));

  /* ---------- drawer ---------- */
  const drawer = $("[data-dx-drawer]");
  const d = (k) => $(`[data-d="${k}"]`, drawer);
  function select(id, fly) {
    const f = state.byId.get(String(id)); if (!f) return;
    if (state.selected && map.getSource("dx-b")) map.setFeatureState({ source: "dx-b", id: state.selected }, { sel: false });
    state.selected = f.properties.building_id;
    map.setFeatureState({ source: "dx-b", id: state.selected }, { sel: true });
    refreshMarkers();
    if (fly) { const c = centroid(f.geometry); if (Number.isFinite(c[0])) map.easeTo({ center: c, zoom: Math.max(map.getZoom(), 17.3), duration: 700 }); }
    const p = f.properties; const bad = unsuitable(p);
    d("kind").textContent = kindOf(p);
    d("name").textContent = nameOf(p);
    d("sub").textContent = `${roofWord(p)}${p.material_tagged ? "" : " (assumed)"} · ${Math.max(1, Math.round((+p.height_m || 3) / 3.1))} floor${Math.round((+p.height_m || 3) / 3.1) > 1 ? "s" : ""}`;
    d("t_in").textContent = `${fmt(p.t_in_base)} °C`; d("t_wb").textContent = `Wet-bulb ${fmt(p.t_wb_base)} °C`;
    d("t_in2").textContent = bad ? "—" : `${fmt(p.t_in_cool)} °C`; d("t_wb2").textContent = bad ? "Not suitable" : `Wet-bulb ${fmt(p.t_wb_cool)} °C`;
    const facts = [
      ["Roof reflectance", `${fmt(p.albedo_base, 2)}${bad ? "" : ` → ${fmt(p.albedo_cool, 2)}`}`],
      ["Roof surface, at its hottest", `${fmt(p.t_roof_base)} °C${bad ? "" : ` → ${fmt(p.t_roof_cool)} °C`}`],
      ...(Number.isFinite(+p.dose_base) ? [
        ["Heat dose, worst spell", `${int(p.dose_base)}${bad ? "" : ` → ${int(p.dose_cool)}`} °C·h`],
        ["Coolest room at night", `${fmt(p.t_night_min_base)} °C${bad ? "" : ` → ${fmt(p.t_night_min_cool)} °C`}`],
      ] : []),
      ...(Number.isFinite(+p.t_in_base_alt) ? [
        ["If the roof is metal sheet", `Room ${fmt(p.t_in_base_alt)} °C${Number.isFinite(+p.dose_base_alt) ? `, dose ${int(p.dose_base_alt)} °C·h` : ""}`],
      ] : []),
      ["Roof area", `${int(p.area_m2)} m²`], ["People under the roof (est.)", String(p.occupants)],
      ["Height", `${fmt(p.height_m)} m`], ["Roof sky view", fmt(p.svf, 2)],
      ...(() => {
        // Cost from the user's own price; power and payback only for homes that run AC.
        const cost = (+p.area_m2 || 0) * clamp($("[data-dx-cost]").value, 1, 1e6, 210);
        const tariff = $("[data-dx-cur]").value === "INR" ? 8.5 : 0.10;
        const kwh = +p.kwh_saved_if_ac;
        const relief = +p.relief_t_in;
        const pay = Number.isFinite(kwh) && kwh > 0 ? cost / (kwh * tariff) : NaN;
        return [
          ["Coating cost (est.)", money(cost)],
          ["Cost per degree cooler", !bad && relief >= 0.1 ? money(cost / relief) : "—"],
          ["Power saved, if air-conditioned", !bad && Number.isFinite(kwh) ? `${int(kwh)} kWh a year` : "—"],
          ["Payback, if air-conditioned", !bad && pay < 90 ? `${fmt(pay)} years` : "—"],
        ];
      })(),
      ["Reflectance from", p.albedo_source || "—"],
      ["Confidence", confText(p)],
    ];
    d("facts").replaceChildren(...facts.flatMap(([k, v]) => [el("dt", "", k), el("dd", "", v)]));
    d("advice").textContent = bad ? "Do not coat this roof." : (p.recommended_intervention || "Reflective roof coating");
    d("why").textContent = [p.action_rationale || "", (p.confidence_reasons || []).length ? `Confidence: ${p.confidence_reasons.join("; ")}.` : ""].filter(Boolean).join(" ");
    const a = state.ann[p.building_id] || {};
    $$("[data-st]", drawer).forEach((b) => b.classList.toggle("is-on", (a.status || "") === b.dataset.st));
    d("note").value = a.note || "";
    drawer.hidden = false;
    $$("[data-dx-rows] tr").forEach((tr) => tr.classList.toggle("is-sel", tr.dataset.id === String(state.selected)));
  }
  function closeDrawer() {
    if (state.selected && map.getSource("dx-b")) map.setFeatureState({ source: "dx-b", id: state.selected }, { sel: false });
    state.selected = null; drawer.hidden = true; refreshMarkers();
    $$("[data-dx-rows] tr.is-sel").forEach((tr) => tr.classList.remove("is-sel"));
  }
  $("[data-dx-close]").addEventListener("click", closeDrawer);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !drawer.hidden && $("[data-dx-modal]").hidden) closeDrawer(); });

  function setAnn(id, patch) {
    const cur = { status: "", note: "", ...(state.ann[id] || {}), ...patch };
    if (!cur.status && !cur.note) delete state.ann[id]; else state.ann[id] = cur;
    map.setFeatureState({ source: "dx-b", id }, { st: cur.status, noted: !!(cur.status || cur.note) });
    refreshMarkers();
    markDirty(false);
  }
  $$("[data-st]", drawer).forEach((b) => b.addEventListener("click", () => {
    if (!state.selected) return;
    setAnn(state.selected, { status: b.dataset.st });
    $$("[data-st]", drawer).forEach((x) => x.classList.toggle("is-on", x === b));
    if (state.mode === "advice" || state.mode === "plan" || state.scenario) setMode(state.mode);
    if (!$("[data-dx-pane='buildings']").hidden) renderTable();
  }));
  let noteTimer;
  d("note").addEventListener("input", () => { clearTimeout(noteTimer); const id = state.selected; const v = d("note").value; noteTimer = setTimeout(() => setAnn(id, { note: v }), 400); });

  /* ---------- plan ---------- */
  async function makePlan() {
    if (!state.features.length) { toast("Analyse an area first."); return; }
    const btn = $("[data-dx-plan]"); btn.disabled = true; btn.textContent = "Planning…";
    try {
      const excl = Object.entries(state.ann).filter(([, a]) => a.status === "exclude").map(([id]) => id);
      const out = await api("/api/v1/workspace/plan", {
        method: "POST",
        body: JSON.stringify({
          features: slim(), budget: clamp($("[data-dx-budget]").value, 0, 1e12, 0), cost_per_m2: clamp($("[data-dx-cost]").value, 0.01, 1e6, 210),
          study_area_m2: bboxArea(state.bbox), excluded_ids: excl, strategy: $("[data-dx-strategy]").value,
        }),
      });
      state.plan = { ...out.plan, currency: $("[data-dx-cur]").value };
      state.planIds = new Set(state.plan.selected_building_ids.map(String));
      syncFeatureStates(); showPlan(); setMode("plan"); markDirty(false);
    } catch (err) { toast(err.message); } finally { btn.disabled = false; btn.textContent = "Make the plan"; }
  }
  $("[data-dx-plan]").addEventListener("click", makePlan);
  const STRATEGY_NOTE = {
    people: "Roofs are chosen by wet-bulb relief × people under the roof ÷ cost, weighted towards the hottest rooms. Roofs you exclude are skipped.",
    all: "Every suitable roof is coated. The budget is ignored, so you see what a full programme costs and achieves.",
    largest: "The largest 10% of suitable roofs: few contracts, most area. A budget above zero caps the spend.",
    darkest: "The 10% of suitable roofs that reflect least, where coating changes reflectance most. A budget above zero caps the spend.",
  };
  $("[data-dx-strategy]").addEventListener("input", (e) => { $("[data-dx-strategy-note]").textContent = STRATEGY_NOTE[e.target.value] || STRATEGY_NOTE.people; });

  function showPlan() {
    const p = state.plan; if (!p) return;
    const v = {
      buildings_selected: `${int(p.buildings_selected)} of ${int(p.buildings_eligible)}`, spend: money(p.spend), people_protected: int(p.people_protected),
      mean_relief_t_wb_c: p.mean_relief_t_wb_c ? `−${fmt(p.mean_relief_t_wb_c, 2)} °C` : "—",
      cost_per_person: p.cost_per_person ? money(p.cost_per_person) : "—",
      outdoor_cooling_c: p.outdoor_cooling_c !== undefined ? `−${fmt(p.outdoor_cooling_c, 2)} °C` : "—",
    };
    Object.entries(v).forEach(([k, val]) => { $(`[data-p="${k}"]`).textContent = val; });
    $("[data-dx-plan-out]").hidden = false;
    drawCurve();
  }
  function drawCurve() {
    const p = state.plan; const svg = $("[data-dx-curve]"); const NS = "http://www.w3.org/2000/svg";
    svg.replaceChildren();
    const pts = p.curve || []; if (!pts.length) { $("[data-dx-curve-cap]").textContent = "No roof here would benefit from coating."; return; }
    const W = 320, H = 150, L = 6, B = 20, T = 8;
    const maxX = pts[pts.length - 1].spend || 1, maxY = pts[pts.length - 1].person_degree_relief || 1;
    const X = (x) => L + (x / maxX) * (W - L - 6), Y = (y) => H - B - (y / maxY) * (H - B - T);
    const mk = (tag, attrs) => { const n = document.createElementNS(NS, tag); Object.entries(attrs).forEach(([k, val]) => n.setAttribute(k, val)); svg.append(n); return n; };
    mk("line", { x1: L, y1: H - B, x2: W, y2: H - B, stroke: "rgba(13,15,18,.18)" });
    const dpath = [`M${X(0)},${Y(0)}`].concat(pts.map((q) => `L${X(q.spend).toFixed(1)},${Y(q.person_degree_relief).toFixed(1)}`)).join(" ");
    mk("path", { d: `${dpath} L${X(maxX)},${H - B} L${X(0)},${H - B} Z`, fill: "rgba(18,82,207,.08)" });
    mk("path", { d: dpath, fill: "none", stroke: "#1252cf", "stroke-width": 2 });
    const bx = X(Math.min(p.spend, maxX));
    mk("line", { x1: bx, y1: T, x2: bx, y2: H - B, stroke: "#0d0f12", "stroke-dasharray": "3 3" });
    const lbl = mk("text", { x: Math.min(bx + 4, W - 70), y: T + 10, "font-size": 11, fill: "#0d0f12", "font-family": "IBM Plex Mono, monospace" }); lbl.textContent = "your budget";
    const t1 = mk("text", { x: L, y: H - 4, "font-size": 11, fill: "#646a73", "font-family": "IBM Plex Mono, monospace" }); t1.textContent = money(0);
    const t2 = mk("text", { x: W - 4, y: H - 4, "font-size": 11, fill: "#646a73", "text-anchor": "end", "font-family": "IBM Plex Mono, monospace" }); t2.textContent = money(maxX);
    const share = maxY ? Math.round((100 * (p.person_degree_relief_wet_bulb || 0)) / maxY) : 0;
    $("[data-dx-curve-cap]").textContent = `Coating every suitable roof would cost ${money(p.full_programme_cost)}. Your budget buys ${share}% of the total benefit (people × wet-bulb relief). The steep start is where money does the most.`;
  }

  /* ---------- save / projects ---------- */
  const savedEl = $("[data-dx-saved]");
  let autosaveTimer;
  function markDirty(results) {
    state.dirty = true; if (results) state.resultsDirty = true;
    savedEl.textContent = state.project ? "Saving…" : "Not saved";
    if (state.project) { clearTimeout(autosaveTimer); autosaveTimer = setTimeout(() => save(true), 1500); }
  }
  function payload(includeResults) {
    const b = { name: $("[data-dx-name]").value.trim() || "Untitled project", annotations: state.ann, plan: state.plan || {} };
    if (state.conditions) b.conditions = { ...state.conditions, budget: +$("[data-dx-budget]").value, cost_per_m2: +$("[data-dx-cost]").value, currency: $("[data-dx-cur]").value };
    if (state.bbox) b.bbox = state.bbox;
    if (includeResults && state.features.length) b.results = { type: "FeatureCollection", meta: state.meta, features: state.features };
    return b;
  }
  let saving = null;
  async function save(quiet) {
    if (saving) { await saving; if (!state.dirty) return state.project; }
    saving = (async () => {
      try {
        if (!state.project) {
          const p = await api("/api/v1/workspace/projects", { method: "POST", body: JSON.stringify(payload(true)) });
          state.project = p; history.replaceState(null, "", `?project=${encodeURIComponent(p.project_id)}`);
        } else {
          await api(`/api/v1/workspace/projects/${encodeURIComponent(state.project.project_id)}`, { method: "PATCH", body: JSON.stringify(payload(state.resultsDirty)) });
        }
        state.dirty = false; state.resultsDirty = false;
        savedEl.textContent = `Saved ${new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}`;
        if (!quiet) toast("Project saved.");
      } catch (err) { savedEl.textContent = "Not saved"; toast(`Could not save: ${err.message}`); }
      finally { saving = null; }
    })();
    await saving;
    return state.project;
  }
  $("[data-dx-save]").addEventListener("click", () => save(false));
  $("[data-dx-name]").addEventListener("change", () => markDirty(false));
  window.addEventListener("beforeunload", (e) => { if (state.dirty && state.features.length) { e.preventDefault(); e.returnValue = ""; } });

  async function openProject(id) {
    try {
      const p = await api(`/api/v1/workspace/projects/${encodeURIComponent(id)}`);
      await mapReady;
      state.project = p; state.ann = p.annotations || {};
      $("[data-dx-name]").value = p.name;
      const c = p.conditions || {};
      if (c.t_amb) { $("[data-dx-tamb]").value = c.t_amb; climateSel.value = "custom"; lockInputs(); }
      if (c.rh_amb) $("[data-dx-rh]").value = c.rh_amb;
      if (c.target_albedo) $("[data-dx-alb]").value = Number(c.target_albedo).toFixed(2);
      if (c.currency) $("[data-dx-cur]").value = c.currency;
      if (c.budget) $("[data-dx-budget]").value = c.budget;
      if (c.cost_per_m2) $("[data-dx-cost]").value = c.cost_per_m2;
      if (p.results && p.results.features && p.results.features.length) {
        state.plan = p.plan && p.plan.selected_building_ids ? p.plan : null;
        state.planIds = new Set(((state.plan || {}).selected_building_ids || []).map(String));
        setResults(p.results.features, p.results.meta || {}, c, p.bbox);
        if (p.bbox && p.bbox.length === 4) map.fitBounds([[p.bbox[0], p.bbox[1]], [p.bbox[2], p.bbox[3]]], { duration: 0, pitch: 45 });
        await refreshSummary();
        if (state.plan) showPlan();
      }
      state.dirty = false; state.resultsDirty = false;
      savedEl.textContent = `Saved ${new Date(p.updated_at * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })}`;
    } catch (err) { toast(`Could not open the project: ${err.message}`); history.replaceState(null, "", location.pathname); }
  }

  const modal = $("[data-dx-modal]");
  async function showProjects() {
    modal.hidden = false;
    const list = $("[data-dx-project-list]"); list.replaceChildren(el("li", "dx-fine", "Loading…"));
    try {
      const { projects } = await api("/api/v1/workspace/projects");
      if (!projects.length) { list.replaceChildren(el("li", "dx-fine", "No saved projects yet. Analyse an area, then press Save.")); return; }
      list.replaceChildren(...projects.map((p) => {
        const li = el("li"); const open = el("a"); open.href = `?project=${encodeURIComponent(p.project_id)}`;
        open.append(el("b", "", p.name));
        const s = p.summary || {};
        open.append(el("small", "", [s.buildings ? `${int(s.buildings)} buildings` : "No analysis", p.plan && p.plan.buildings_selected ? `${int(p.plan.buildings_selected)} roofs planned` : null,
          new Date(p.updated_at * 1000).toLocaleDateString([], { dateStyle: "medium" })].filter(Boolean).join(" · ")));
        const del = el("button", "dx-del", "Delete"); del.type = "button";
        del.addEventListener("click", async () => {
          if (!confirm(`Delete "${p.name}"? This cannot be undone.`)) return;
          try {
            await api(`/api/v1/workspace/projects/${encodeURIComponent(p.project_id)}`, { method: "DELETE" });
            li.remove();
            if (state.project && state.project.project_id === p.project_id) { state.project = null; history.replaceState(null, "", location.pathname); savedEl.textContent = "Not saved"; }
          } catch (err) { toast(err.message); }
        });
        li.append(open, del); return li;
      }));
    } catch (err) { list.replaceChildren(el("li", "dx-fine", err.message)); }
  }
  $("[data-dx-projects]").addEventListener("click", showProjects);
  $("[data-dx-modal-close]").addEventListener("click", () => { modal.hidden = true; });
  modal.addEventListener("click", (e) => { if (e.target === modal) modal.hidden = true; });
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") modal.hidden = true; });
  $("[data-dx-new]").addEventListener("click", () => { location.href = location.pathname; });

  /* ---------- export ---------- */
  const menuBtn = $("[data-dx-export-btn]"), menu = $("[data-dx-export-menu]");
  menuBtn.addEventListener("click", (e) => { e.stopPropagation(); menu.hidden = !menu.hidden; menuBtn.setAttribute("aria-expanded", String(!menu.hidden)); });
  document.addEventListener("click", () => { menu.hidden = true; menuBtn.setAttribute("aria-expanded", "false"); });

  const csvCell = (v) => {
    let s = v === null || v === undefined ? "" : String(v);
    if (/^[=+\-@\t\r]/.test(s) && !/^-?\d+(\.\d+)?$/.test(s)) s = "'" + s;
    return /[",\n\r]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s;
  };
  const toCsv = (cols, rows) => "﻿" + [cols.join(",")].concat(rows.map((r) => cols.map((c) => csvCell(r[c])).join(","))).join("\r\n");
  function download(name, type, text) {
    const url = URL.createObjectURL(new Blob([text], { type }));
    const a = document.createElement("a"); a.href = url; a.download = name; document.body.append(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  const slug = () => ($("[data-dx-name]").value.trim() || "openalbedo").toLowerCase().replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "").slice(0, 40) || "openalbedo";
  const COLS = ["building_id", "name", "lat", "lon", "typology", "material", "material_tagged", "area_m2", "height_m", "occupants", "svf", "albedo_base", "albedo_cool", "albedo_source", "confidence", "confidence_label",
    "t_in_base", "t_in_cool", "relief_t_in", "t_wb_base", "t_wb_cool", "relief_t_wb", "t_roof_base", "t_roof_cool", "dose_base", "dose_cool", "t_night_min_base", "t_night_min_cool", "t_in_base_alt", "t_wb_base_alt", "dose_base_alt", "suitable", "in_plan", "status", "note", "recommended_intervention", "action_rationale"];
  function exportRows(onlyPlan) {
    return state.features.filter((f) => !onlyPlan || state.planIds.has(String(f.properties.building_id))).map((f) => {
      const p = f.properties; const [lon, lat] = centroid(f.geometry); const a = state.ann[p.building_id] || {};
      return { ...p, name: nameOf(p), lat: lat.toFixed(6), lon: lon.toFixed(6), suitable: !unsuitable(p), in_plan: state.planIds.has(String(p.building_id)), status: STATUS_LABEL[a.status || ""], note: a.note || "" };
    }).sort((x, y) => (+y.t_wb_base) - (+x.t_wb_base));
  }
  async function doExport(kind) {
    menu.hidden = true;
    if (!state.features.length) { toast("Analyse an area first."); return; }
    const day = new Date().toISOString().slice(0, 10);
    if (kind === "csv") download(`${slug()}-buildings-${day}.csv`, "text/csv;charset=utf-8", toCsv(COLS, exportRows(false)));
    else if (kind === "plan") {
      if (!state.plan) { goTab("plan"); toast("Make a plan first."); return; }
      download(`${slug()}-plan-${day}.csv`, "text/csv;charset=utf-8", toCsv(COLS.concat(["coating_cost"]), exportRows(true).map((r) => ({ ...r, coating_cost: Math.round((+r.area_m2 || 0) * state.plan.cost_per_m2) }))));
    } else if (kind === "geojson") {
      const fc = { type: "FeatureCollection", properties: { generator: "OpenAlbedo Deep Explorer", conditions: state.conditions, bbox: state.bbox, note: "Modeled values, not measurements" },
        features: state.features.map((f) => ({ ...f, properties: { ...f.properties, in_plan: state.planIds.has(String(f.properties.building_id)), status: (state.ann[f.properties.building_id] || {}).status || "", note: (state.ann[f.properties.building_id] || {}).note || "" } })) };
      download(`${slug()}-${day}.geojson`, "application/geo+json", JSON.stringify(fc));
    } else if (kind === "report") {
      const win = window.open("about:blank", "_blank");
      const p = await save(true);
      if (p && win) win.location.href = `/explorer/deep/projects/${encodeURIComponent(p.project_id)}/report`;
      else if (win) win.close();
    }
  }
  $$("[data-dx-export]").forEach((b) => b.addEventListener("click", () => doExport(b.dataset.dxExport)));

  /* ---------- search ---------- */
  const q = $("[data-dx-q]"), sug = $("[data-dx-suggest]");
  let sTimer, sAbort, sItems = [], sIdx = -1;
  q.addEventListener("input", () => { clearTimeout(sTimer); const v = q.value.trim(); if (v.length < 2) { closeSug(); return; } sTimer = setTimeout(() => fetchSug(v), 220); });
  async function fetchSug(v) {
    if (sAbort) sAbort.abort(); sAbort = new AbortController(); const c = map.getCenter();
    try {
      const r = await fetch(`/api/v1/explore/suggest?q=${encodeURIComponent(v)}&limit=6&lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`, { signal: sAbort.signal });
      const j = await r.json(); sItems = (j.suggestions || []).filter((s) => Number.isFinite(+s.lat) && Number.isFinite(+s.lon)); renderSug();
    } catch (e) { if (e.name !== "AbortError") closeSug(); }
  }
  function renderSug() {
    sIdx = -1; if (!sItems.length) { closeSug(); return; }
    sug.replaceChildren(...sItems.map((s, i) => { const li = el("li", "", s.display_name || s.name); li.setAttribute("role", "option"); li.id = `dx-sug-${i}`; li.addEventListener("mousedown", (e) => { e.preventDefault(); pick(i); }); return li; }));
    sug.hidden = false; q.setAttribute("aria-expanded", "true");
  }
  function closeSug() { sug.hidden = true; q.setAttribute("aria-expanded", "false"); sItems = []; }
  function pick(i) { const s = sItems[i]; if (!s) return; q.value = s.name || s.display_name || q.value; closeSug(); map.flyTo({ center: [+s.lon, +s.lat], zoom: 16, pitch: 45, duration: 1200 }); }
  q.addEventListener("keydown", (e) => {
    if (sug.hidden) return; const items = [...sug.children];
    if (e.key === "ArrowDown" || e.key === "ArrowUp") { e.preventDefault(); sIdx = (sIdx + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length; items.forEach((n, i) => n.classList.toggle("is-on", i === sIdx)); q.setAttribute("aria-activedescendant", items[sIdx].id); }
    else if (e.key === "Escape") closeSug();
  });
  $("[data-dx-search]").addEventListener("submit", (e) => { e.preventDefault(); if (sItems.length) pick(Math.max(sIdx, 0)); });
  q.addEventListener("blur", () => setTimeout(closeSug, 120));
  $("[data-dx-cur]").addEventListener("change", () => {
    // Keep the defaults sensible when switching currency (₹210/m² ≈ $2.5/m²).
    const usd = $("[data-dx-cur]").value === "USD";
    $("[data-dx-cost]").value = usd ? 2.5 : 210; $("[data-dx-budget]").value = usd ? 30000 : 2500000;
    if (state.plan) toast("Currency changed. Make the plan again to update it.");
  });

  /* ---------- start ---------- */
  const params = new URLSearchParams(location.search);
  const pid = params.get("project");
  if (pid) openProject(pid);
  else {
    const lat = parseFloat(params.get("lat")), lon = parseFloat(params.get("lon"));
    if (Number.isFinite(lat) && Number.isFinite(lon)) map.jumpTo({ center: [lon, lat], zoom: 16.5 });
  }
})();
