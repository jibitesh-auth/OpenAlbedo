/**
 * OpenAlbedo High-Performance 3D Global Microclimate Dashboard Controller
 * Powered by MapLibre GL JS, Live OpenStreetMap Overpass Streaming & CRIMS Simulation
 */

document.addEventListener("DOMContentLoaded", () => {
  // --- 1. Global Presets & Map Initialization ---
  const GLOBAL_PRESETS = {
    bhubaneswar: {
      label: "Bhubaneswar Core (Live Overture)",
      center: [85.8315, 20.2895],
      zoom: 16.4,
      tAmb: 41.5,
      rhAmb: 55,
      iSolar: 920,
      useLocalOverture: true
    },
    phoenix: {
      label: "Phoenix, AZ (Desert Heat)",
      center: [-112.0740, 33.4484],
      zoom: 16.4,
      tAmb: 44.5,
      rhAmb: 16,
      iSolar: 1020,
      useLocalOverture: false
    },
    cairo: {
      label: "Cairo, Egypt (Dense Canyon)",
      center: [31.2357, 30.0444],
      zoom: 16.4,
      tAmb: 42.0,
      rhAmb: 28,
      iSolar: 980,
      useLocalOverture: false
    },
    paris: {
      label: "Paris, France (Urban Heatwave)",
      center: [2.3522, 48.8566],
      zoom: 16.4,
      tAmb: 38.0,
      rhAmb: 42,
      iSolar: 820,
      useLocalOverture: false
    },
    jakarta: {
      label: "Jakarta, Indonesia (Humid Tropics)",
      center: [106.8272, -6.1751],
      zoom: 16.4,
      tAmb: 36.0,
      rhAmb: 74,
      iSolar: 890,
      useLocalOverture: false
    },
    delhi: {
      label: "New Delhi, India",
      center: [77.2195, 28.6328],
      zoom: 16.0,
      tAmb: 44.0,
      rhAmb: 38,
      iSolar: 960,
      useLocalOverture: false
    }
  };

  const BHUBANESWAR_BBOX = [85.755, 20.205, 85.895, 20.365];

  const GLOBAL_HEAT_ATLAS = {
    type: "FeatureCollection",
    features: [
      { type: "Feature", geometry: { type: "Point", coordinates: [85.8315, 20.2895] }, properties: { key: "bhubaneswar", name: "Bhubaneswar", albedo: 0.22, tAmb: 41.5, rhAmb: 55, iSolar: 920, relief: 10.2 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [77.2195, 28.6328] }, properties: { key: "delhi", name: "New Delhi", albedo: 0.23, tAmb: 44.0, rhAmb: 38, iSolar: 960, relief: 9.8 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [72.8777, 19.0760] }, properties: { name: "Mumbai", albedo: 0.21, tAmb: 36.5, rhAmb: 72, iSolar: 910, relief: 8.9 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [88.3639, 22.5726] }, properties: { name: "Kolkata", albedo: 0.21, tAmb: 39.5, rhAmb: 68, iSolar: 910, relief: 9.4 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [80.2707, 13.0827] }, properties: { name: "Chennai", albedo: 0.24, tAmb: 39.0, rhAmb: 66, iSolar: 950, relief: 9.1 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [72.5714, 23.0225] }, properties: { name: "Ahmedabad", albedo: 0.23, tAmb: 44.5, rhAmb: 30, iSolar: 990, relief: 10.6 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [77.5946, 12.9716] }, properties: { name: "Bengaluru", albedo: 0.25, tAmb: 34.0, rhAmb: 52, iSolar: 920, relief: 8.1 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [78.4867, 17.3850] }, properties: { name: "Hyderabad", albedo: 0.24, tAmb: 41.0, rhAmb: 40, iSolar: 940, relief: 9.5 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [90.4125, 23.8103] }, properties: { name: "Dhaka", albedo: 0.19, tAmb: 38.5, rhAmb: 70, iSolar: 890, relief: 10.8 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [67.0011, 24.8607] }, properties: { name: "Karachi", albedo: 0.24, tAmb: 41.0, rhAmb: 58, iSolar: 970, relief: 9.6 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [74.3587, 31.5204] }, properties: { name: "Lahore", albedo: 0.23, tAmb: 44.0, rhAmb: 36, iSolar: 960, relief: 10.1 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [106.8272, -6.1751] }, properties: { key: "jakarta", name: "Jakarta", albedo: 0.22, tAmb: 36.0, rhAmb: 74, iSolar: 890, relief: 9.0 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [100.5018, 13.7563] }, properties: { name: "Bangkok", albedo: 0.22, tAmb: 38.5, rhAmb: 66, iSolar: 920, relief: 9.5 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [120.9842, 14.5995] }, properties: { name: "Manila", albedo: 0.20, tAmb: 36.5, rhAmb: 73, iSolar: 910, relief: 9.7 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [106.6297, 10.8231] }, properties: { name: "Ho Chi Minh City", albedo: 0.21, tAmb: 37.0, rhAmb: 69, iSolar: 910, relief: 9.3 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [31.2357, 30.0444] }, properties: { key: "cairo", name: "Cairo", albedo: 0.27, tAmb: 42.0, rhAmb: 28, iSolar: 980, relief: 8.8 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [46.6753, 24.7136] }, properties: { name: "Riyadh", albedo: 0.30, tAmb: 45.5, rhAmb: 14, iSolar: 1040, relief: 9.2 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [55.2708, 25.2048] }, properties: { name: "Dubai", albedo: 0.28, tAmb: 43.5, rhAmb: 42, iSolar: 1010, relief: 9.0 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [32.5599, 15.5007] }, properties: { name: "Khartoum", albedo: 0.26, tAmb: 44.5, rhAmb: 22, iSolar: 1020, relief: 9.9 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [3.3792, 6.5244] }, properties: { name: "Lagos", albedo: 0.19, tAmb: 34.5, rhAmb: 78, iSolar: 870, relief: 9.8 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [36.8219, -1.2921] }, properties: { name: "Nairobi", albedo: 0.23, tAmb: 29.0, rhAmb: 52, iSolar: 940, relief: 7.5 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [28.0473, -26.2041] }, properties: { name: "Johannesburg", albedo: 0.25, tAmb: 31.0, rhAmb: 40, iSolar: 960, relief: 7.8 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [2.3522, 48.8566] }, properties: { key: "paris", name: "Paris", albedo: 0.22, tAmb: 38.0, rhAmb: 42, iSolar: 820, relief: 8.6 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [-3.7038, 40.4168] }, properties: { name: "Madrid", albedo: 0.26, tAmb: 40.5, rhAmb: 26, iSolar: 950, relief: 8.9 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [23.7275, 37.9838] }, properties: { name: "Athens", albedo: 0.28, tAmb: 40.0, rhAmb: 34, iSolar: 940, relief: 8.4 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [12.4964, 41.9028] }, properties: { name: "Rome", albedo: 0.25, tAmb: 38.5, rhAmb: 44, iSolar: 890, relief: 8.3 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [-0.1276, 51.5072] }, properties: { name: "London", albedo: 0.21, tAmb: 33.5, rhAmb: 48, iSolar: 760, relief: 7.9 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [-112.0740, 33.4484] }, properties: { key: "phoenix", name: "Phoenix", albedo: 0.24, tAmb: 44.5, rhAmb: 16, iSolar: 1020, relief: 10.4 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [-118.2437, 34.0522] }, properties: { name: "Los Angeles", albedo: 0.24, tAmb: 37.5, rhAmb: 38, iSolar: 950, relief: 8.6 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [-95.3698, 29.7604] }, properties: { name: "Houston", albedo: 0.22, tAmb: 39.0, rhAmb: 65, iSolar: 930, relief: 9.2 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [-80.1918, 25.7617] }, properties: { name: "Miami", albedo: 0.26, tAmb: 35.5, rhAmb: 74, iSolar: 910, relief: 8.4 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [-99.1332, 19.4326] }, properties: { name: "Mexico City", albedo: 0.23, tAmb: 32.0, rhAmb: 38, iSolar: 990, relief: 8.5 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [-46.6333, -23.5505] }, properties: { name: "Sao Paulo", albedo: 0.21, tAmb: 34.0, rhAmb: 58, iSolar: 920, relief: 8.7 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [-58.3816, -34.6037] }, properties: { name: "Buenos Aires", albedo: 0.24, tAmb: 36.0, rhAmb: 54, iSolar: 890, relief: 8.4 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [139.6917, 35.6895] }, properties: { name: "Tokyo", albedo: 0.22, tAmb: 37.5, rhAmb: 64, iSolar: 880, relief: 9.1 } },
      { type: "Feature", geometry: { type: "Point", coordinates: [151.2093, -33.8688] }, properties: { name: "Sydney", albedo: 0.25, tAmb: 36.5, rhAmb: 46, iSolar: 930, relief: 8.5 } }
    ]
  };

  let activeBasemap = "map"; // Default crisp Street 3D Map (Satellite 30cm one click away)

  if (!window.maplibregl || typeof window.maplibregl.Map !== "function") {
    const statusEl = document.getElementById("explore-status");
    if (statusEl) {
      statusEl.dataset.tone = "error";
      statusEl.textContent = "The 3D map library could not load. Check your connection and reload the Explorer.";
    }
    return;
  }

  if (window.pmtiles && typeof maplibregl.addProtocol === "function") {
    const pmtilesProtocol = new pmtiles.Protocol();
    maplibregl.addProtocol("pmtiles", pmtilesProtocol.tile);
  }

  const urlParams = new URLSearchParams(window.location.search);
  const initLat = parseFloat(urlParams.get("lat"));
  const initLon = parseFloat(urlParams.get("lon"));
  const initBid = urlParams.get("bid") || "";
  const hasDeepCenter = Number.isFinite(initLat) && Number.isFinite(initLon);

  const map = new maplibregl.Map({
    container: "map",
    style: "https://tiles.openfreemap.org/styles/liberty",
    center: hasDeepCenter ? [initLon, initLat] : GLOBAL_PRESETS.bhubaneswar.center,
    zoom: hasDeepCenter ? 17.5 : 12.8,
    pitch: hasDeepCenter ? 42 : 0,
    bearing: 0,
    antialias: true,
    fadeDuration: 0,
    maxTileCacheSize: 1000,
    refreshExpiredTiles: false
  });

  // Exposed for diagnostics and integration tests without altering UI behavior.
  window._openalbedoMap = map;

  // Google-Earth-style 3D spherical globe + glowing space horizon (MapLibre GL v5+)
  map.on("style.load", () => {
    // Patch the stock 3D layer before its first paint; missing render heights in
    // OpenFreeMap tiles otherwise emit worker warnings for null numeric values.
    if (map.getLayer("building-3d")) {
      map.setPaintProperty("building-3d", "fill-extrusion-base", ["coalesce", ["get", "render_min_height"], 0]);
      map.setPaintProperty("building-3d", "fill-extrusion-height", ["coalesce", ["get", "render_height"], 0]);
      if (typeof map.setLayerZoomRange === "function") {
        map.setLayerZoomRange("building-3d", 13.5, 24);
      }
    }
    // OpenFreeMap shield sprites expect a present ref_length; tiles with null
    // values otherwise emit repeated worker warnings. Render an unknown sprite
    // instead so shields stay silent and legible on imperfect vector tiles.
    const shieldLength = ["case", ["has", "ref_length"], ["to-string", ["get", "ref_length"]], "unknown"];
    const shieldNetwork = ["case", ["has", "network"], ["to-string", ["get", "network"]], "us"];
    const shieldRef = ["case", ["has", "ref"], ["to-string", ["get", "ref"]], ""];
    const shieldGeometry = ["match", ["geometry-type"], ["LineString", "MultiLineString"], true, false];
    const shieldLengthGate = ["<=", ["coalesce", ["get", "ref_length"], 7], 6];
    if (map.getLayer("highway-shield-non-us")) {
      map.setLayoutProperty("highway-shield-non-us", "icon-image", ["concat", "road_", shieldLength]);
      map.setLayoutProperty("highway-shield-non-us", "text-field", shieldRef);
      map.setFilter("highway-shield-non-us", ["all", shieldLengthGate, shieldGeometry,
        ["match", ["get", "network"], ["us-highway", "us-interstate", "us-state"], false, true]]);
    }
    if (map.getLayer("highway-shield-us-interstate")) {
      map.setLayoutProperty("highway-shield-us-interstate", "icon-image", ["concat", shieldNetwork, "_", shieldLength]);
      map.setLayoutProperty("highway-shield-us-interstate", "text-field", shieldRef);
      map.setFilter("highway-shield-us-interstate", ["all", shieldLengthGate, shieldGeometry,
        ["match", ["get", "network"], ["us-interstate"], true, false]]);
    }
    if (map.getLayer("road_shield_us")) {
      map.setLayoutProperty("road_shield_us", "icon-image", ["concat", shieldNetwork, "_", shieldLength]);
      map.setLayoutProperty("road_shield_us", "text-field", shieldRef);
      map.setFilter("road_shield_us", ["all", shieldLengthGate, shieldGeometry,
        ["match", ["get", "network"], ["us-highway", "us-state"], true, false]]);
    }
    if (typeof map.setProjection === "function") {
      map.setProjection({ type: "globe" });
    }
    if (typeof map.setSky === "function") {
      map.setSky({
        "sky-color": "#0b1120",
        "horizon-color": "#1d4ed8",
        "fog-color": "#0b1120",
        "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 1, 5, 1, 7, 0]
      });
    }
  });

  // Flatten pitch automatically when zooming out to country/globe level to prevent WebGL horizon tearing.
  map.on("zoom", () => {
    if (isOrbitalFlying) return;
    if (map.getZoom() < 11.5 && map.getPitch() > 0.5) {
      map.setPitch(0);
    }
  });

  let orbitalFlightSeq = 0;
  let isOrbitalFlying = false;

  function flyGoogleEarth(lon, lat, targetZoom = 16.4) {
    // Respect users who have asked their OS to minimise motion.
    if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
      setStatus("Moving to selected location.");
      map.jumpTo({ center: [lon, lat], zoom: targetZoom, pitch: 0, bearing: 0 });
      isOrbitalFlying = false;
      lastAnalyzedCenterKey = "";
      smartAnalyzeViewport(pendingExploreLabel);
      return;
    }
    // Signature 3-Stage Orbital Earth Flight: Climb to Space -> Rotate Curved Globe -> Swoop onto Roofs
    const mySeq = ++orbitalFlightSeq;
    isOrbitalFlying = true;
    const c = map.getCenter();
    const dDeg = Math.hypot(lon - c.lng, lat - c.lat);
    const orbitZoom = dDeg > 25 ? 2.1 : (dDeg > 6 ? 3.2 : 5.4);
    const glideMs = dDeg > 20 ? 1250 : 950;

    setStatus("Ascending to orbit — spinning 3D Earth...");
    map.easeTo({
      center: [c.lng, c.lat],
      zoom: orbitZoom,
      pitch: 0,
      bearing: 0,
      duration: 750,
      easing: (t) => 1 - Math.pow(1 - t, 3),
      essential: true
    });

    setTimeout(() => {
      if (mySeq !== orbitalFlightSeq) return;
      map.easeTo({
        center: [lon, lat],
        zoom: orbitZoom,
        pitch: 0,
        bearing: 0,
        duration: glideMs,
        easing: (t) => (t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2),
        essential: true
      });

      setTimeout(() => {
        if (mySeq !== orbitalFlightSeq) return;
        map.easeTo({
          center: [lon, lat],
          zoom: targetZoom,
          pitch: 48,
          bearing: -10,
          duration: 1150,
          easing: (t) => 1 - Math.pow(1 - t, 4),
          essential: true
        });
        setTimeout(() => {
          if (mySeq !== orbitalFlightSeq) return;
          isOrbitalFlying = false;
          lastAnalyzedCenterKey = "";
          smartAnalyzeViewport(pendingExploreLabel);
        }, 1220);
      }, glideMs + 30);
    }, 780);
  }

  map.addControl(new maplibregl.NavigationControl({ visualizePitch: true }), "top-right");

  // State Management
  let currentMode = "albedo"; // 'albedo' | 'material' | 'wetbulb' | 'policy'
  let currentScenario = "all"; // 'all' | '1' | '2' | '3'
  let selectedBuildingId = null;
  let selectedBuildingFeature = null;
  let pendingExploreLabel = "Bhubaneswar Core (Live Overture)";
  let moveDebounceTimer = null;
  let lastAnalyzedCenterKey = "";
  let exploreInFlight = false;

  // Active Simulation Parameters
  const simParams = {
    tAmb: 41.5,
    rhAmb: 55,
    iSolar: 920,
    targetAlbedo: 0.72,
    solarHour: 14.0
  };
  let cutawayViewMode = "base"; // 'base' | 'cool'
  let lastSelectedProps = null;
  let dayPlayTimer = null;
  let droneOverlayActive = false;

  // Start clean on initial open; real albedo loads automatically when zooming in (14.5+)
  let buildingsGeoJSON = { type: "FeatureCollection", features: [] };

  // --- 2. Color Expressions for MapLibre (Continuous Multi-Spectral Satellite Spectrum) ---
  const colorExpressions = {
    albedo: [
      "interpolate",
      ["linear"],
      ["coalesce", ["get", "albedo_base"], 0.22],
      0.08, "#e63946", // Dark / soiled roofs (0.08 - 0.12): Red
      0.12, "#e63946",
      0.15, "#f77f00", // Weathered concrete / iron roofs (0.15 - 0.22): Orange
      0.22, "#f77f00",
      0.24, "#70e000", // Clean concrete / tiles (0.24 - 0.32): Lime Green
      0.32, "#70e000",
      0.35, "#00b4d8", // Light commercial decks (0.35 - 0.48): Cyan Blue
      0.48, "#00b4d8",
      0.65, "#ffffff"  // Cool white coatings (alpha >= 0.65): Pure White
    ],
    material: [
      "match",
      ["get", "material"],
      "Corrugated Industrial Metal", "#ff7251",
      "Reinforced Concrete Slab", "#8bd0d8",
      "Clay / Terracotta Tile", "#e3a83b",
      "Green / Vegetated Roof", "#8ccf9b",
      "High-Albedo / Cool Membrane", "#b9a4dc",
      "#94a3b8"
    ],
    wetbulb: [
      "interpolate",
      ["linear"],
      ["coalesce", ["get", "t_wb_base"], 30.0],
      26.0, "#8ccf9b",
      30.0, "#e3a83b",
      32.5, "#e3a83b",
      34.5, "#ff7251"
    ],
    policy: [
      "case",
      ["==", ["get", "is_canyon_gated"], true], "#ff7251",
      ["==", ["get", "material"], "Green / Vegetated Roof"], "#8ccf9b",
      ["==", ["get", "material"], "High-Albedo / Cool Membrane"], "#b9a4dc",
      ["==", ["get", "material"], "Corrugated Industrial Metal"], "#6fc2b8",
      "#8bd0d8"
    ]
  };

  // --- 3. Legend Configurations (True Multi-Color Real Satellite Spectrum) ---
  const legendConfigs = {
    albedo: {
      title: "Rooftop satellite albedo (α)",
      gradient: "linear-gradient(to right, #e63946 0%, #e63946 15%, #f77f00 25%, #f77f00 40%, #70e000 50%, #70e000 65%, #00b4d8 75%, #00b4d8 90%, #ffffff 100%)",
      labels: ["0.08 (Dark)", "0.15 (Weathered)", "0.24 (Clean)", "0.35 (Commercial)", "0.65+ (Cool White)"]
    },
    material: {
      title: "Substrate CNN Classifier",
      gradient: "linear-gradient(to right, #ff7251 20%, #8bd0d8 20% 40%, #e3a83b 40% 60%, #8ccf9b 60% 80%, #b9a4dc 80%)",
      labels: ["Metal", "Concrete", "Clay", "Green", "Membrane"]
    },
    wetbulb: {
      title: "Indoor Wet-Bulb Stress (Twb)",
      gradient: "linear-gradient(to right, #8ccf9b, #e3a83b, #e3a83b, #ff7251)",
      labels: ["< 28 °C (Safe)", "30 °C", "32.5 °C", "> 34.5 °C (Lethal)"]
    },
    policy: {
      title: "Municipal Intervention",
      gradient: "linear-gradient(to right, #8bd0d8 25%, #6fc2b8 25% 50%, #8ccf9b 50% 75%, #ff7251 75%)",
      labels: ["Elastomeric", "Polyurethane", "Living Roof", "Canyon Trap"]
    }
  };

  function updateLegend(mode) {
    const config = legendConfigs[mode];
    if (!config) return;
    document.getElementById("legend-title").textContent = config.title;
    document.getElementById("legend-gradient").style.background = config.gradient;
    const labelsContainer = document.getElementById("legend-labels");
    labelsContainer.innerHTML = "";
    config.labels.forEach(txt => {
      const sp = document.createElement("span");
      sp.textContent = txt;
      labelsContainer.appendChild(sp);
    });
  }

  // --- 4. Status Banner Helpers ---
  const statusEl = document.getElementById("explore-status");
  let statusStamp = 0;
  function setStatus(message, isError = false, isScanning = false) {
    statusStamp += 1;
    statusEl.textContent = message;
    statusEl.setAttribute("aria-live", isError ? "assertive" : "polite");
    if (isError) {
      statusEl.className = "status-banner visible error";
    } else if (isScanning) {
      statusEl.className = "status-banner visible scanning";
    } else {
      statusEl.className = "status-banner visible";
    }
  }
  function clearStatus(stamp) {
    if (stamp !== undefined && stamp !== statusStamp) return;
    statusEl.className = "status-banner";
    statusEl.setAttribute("aria-live", "polite");
  }
  function scheduleStatusClear(delay) {
    const stamp = statusStamp;
    window.setTimeout(() => clearStatus(stamp), delay);
  }
  function syncActive(group, active) {
    group.forEach(item => {
      const isActive = item === active;
      item.classList.toggle("active", isActive);
      if (item.hasAttribute("aria-pressed") || item.dataset.mode || item.dataset.preset || item.dataset.scenario || item.dataset.basemap || item.dataset.cview) {
        item.setAttribute("aria-pressed", String(isActive));
      }
    });
  }

  // --- 5. Map Load & Layer Setup (Crisp Google-Earth 3D Globe Stack) ---
  let libertyGeometryLayers = [];

  function applyBasemapMode(mode) {
    activeBasemap = mode;
    const isSat = mode === "sat" || mode === "satellite";
    const visSat = isSat ? "visible" : "none";
    const visMap = isSat ? "none" : "visible";

    // Hide Liberty vector landcover/roads/bridges in Satellite mode while keeping building vectors queryable cleanly
    for (const lid of libertyGeometryLayers) {
      if (!map.getLayer(lid)) continue;
      if (lid === "building" || lid === "building-3d") {
        map.setLayoutProperty(lid, "visibility", "visible");
      } else {
        map.setLayoutProperty(lid, "visibility", visMap);
      }
    }
    // Hide background 2D/3D building fills so they don't bleed through underneath OpenAlbedo 3D buildings
    if (map.getLayer("building")) map.setPaintProperty("building", "fill-opacity", 0.0);
    if (map.getLayer("building-3d")) map.setPaintProperty("building-3d", "fill-extrusion-opacity", 0.0);

    if (map.getLayer("esri-street-layer")) map.setLayoutProperty("esri-street-layer", "visibility", visMap);
    if (map.getLayer("esri-satellite-layer")) map.setLayoutProperty("esri-satellite-layer", "visibility", visSat);
    if (map.getLayer("eox-s2cloudless-layer")) map.setLayoutProperty("eox-s2cloudless-layer", "visibility", visSat);
    ["ortho-usa-usgs-layer", "ortho-france-ign-layer", "ortho-nl-pdok-layer", "ortho-ch-swisstopo-layer"].forEach(lid => {
      if (map.getLayer(lid)) map.setLayoutProperty(lid, "visibility", visSat);
    });

    if (map.getLayer("bhubaneswar-3d-buildings")) {
      // In Satellite Mode: Use glassmorphic semi-transparency (0.42) so real rooftop textures, tiles, AC units, and solar panels are 100% visible through the thermal tint!
      map.setPaintProperty("bhubaneswar-3d-buildings", "fill-extrusion-opacity", isSat ? 0.42 : 0.85);
    }
  }

  map.on("load", () => {
    const layers = (map.getStyle() && map.getStyle().layers) ? map.getStyle().layers : [];
    const boundaryAnchor = layers.find(l => l.id === "boundary_3") || layers.find(l => l.type === "symbol");
    const anchorId = boundaryAnchor ? boundaryAnchor.id : undefined;

    // Collect Liberty geometry clutter layers between background and borders/text labels
    let beforeBorders = true;
    libertyGeometryLayers = [];
    for (const l of layers) {
      if (l.id === anchorId) {
        beforeBorders = false;
      }
      if (beforeBorders && l.id !== "background") {
        libertyGeometryLayers.push(l.id);
      }
    }

    // Deep space / ocean fallback (never white flash)
    if (map.getLayer("background")) {
      map.setPaintProperty("background", "background-color", "#030816");
    }

    // 1. High-Precision ESRI World Street Map Floor (100% complete global coverage, zero "Map data not available" boxes)
    if (!map.getSource("esri-street")) {
      map.addSource("esri-street", {
        type: "raster",
        tiles: [
          "https://server.arcgisonline.com/ArcGIS/rest/services/World_Street_Map/MapServer/tile/{z}/{y}/{x}"
        ],
        tileSize: 256,
        maxzoom: 19,
        attribution: "&copy; Esri, OpenStreetMap contributors"
      });
    }
    if (!map.getLayer("esri-street-layer")) {
      map.addLayer(
        {
          id: "esri-street-layer",
          type: "raster",
          source: "esri-street",
          minzoom: 0,
          maxzoom: 22,
          paint: { "raster-fade-duration": 0 }
        },
        anchorId
      );
    }

    // 2. Cloud-Free 10m Sentinel-2 Global Earth Floor (Zoom 0..22 continuous underneath ESRI)
    if (!map.getSource("eox-s2cloudless")) {
      map.addSource("eox-s2cloudless", {
        type: "raster",
        tiles: [
          "https://tiles.maps.eox.at/wmts/1.0.0/s2cloudless-2023_3857/default/g/{z}/{y}/{x}.jpg"
        ],
        tileSize: 256,
        maxzoom: 14,
        attribution: "Sentinel-2 cloudless &copy; EOX"
      });
    }
    if (!map.getLayer("eox-s2cloudless-layer")) {
      map.addLayer(
        {
          id: "eox-s2cloudless-layer",
          type: "raster",
          source: "eox-s2cloudless",
          minzoom: 0,
          maxzoom: 22,
          paint: { "raster-fade-duration": 0 }
        },
        anchorId
      );
    }

    // 3. Sharp Global ESRI World Imagery (Zoom 0..19 Sub-Meter Resolution)
    if (!map.getSource("esri-satellite")) {
      map.addSource("esri-satellite", {
        type: "raster",
        tiles: [
          "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"
        ],
        tileSize: 256,
        maxzoom: 19,
        attribution: "Imagery &copy; Esri, Maxar, Earthstar Geographics"
      });
    }
    if (!map.getLayer("esri-satellite-layer")) {
      map.addLayer(
        {
          id: "esri-satellite-layer",
          type: "raster",
          source: "esri-satellite",
          minzoom: 0,
          maxzoom: 22,
          paint: {
            "raster-fade-duration": 0,
            "raster-contrast": 0.08,
            "raster-saturation": 0.06
          }
        },
        anchorId
      );
    }

    // 4. Country-Specific Open Ultra-HD Orthophotos (0-cost public feeds, zero requests outside country bounds)
    const openNationalOrthos = [
      {
        id: "ortho-usa-usgs",
        url: "https://basemap.nationalmap.gov/arcgis/rest/services/USGSImageryOnly/MapServer/tile/{z}/{y}/{x}",
        bounds: [-125.0, 24.4, -66.8, 49.5],
        maxzoom: 18,
        attr: "USGS National Map (Public Domain)"
      },
      {
        id: "ortho-france-ign",
        url: "https://data.geopf.fr/wmts?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER=ORTHOIMAGERY.ORTHOPHOTOS&STYLE=normal&FORMAT=image/jpeg&TILEMATRIXSET=PM&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}",
        bounds: [-5.2, 41.3, 9.7, 51.2],
        maxzoom: 20,
        attr: "IGN France 20cm"
      },
      {
        id: "ortho-nl-pdok",
        url: "https://service.pdok.nl/hwh/luchtfotorgb/wmts/v1_0/Actueel_orthoHR/EPSG:3857/{z}/{x}/{y}.jpeg",
        bounds: [3.3, 50.7, 7.3, 53.6],
        maxzoom: 20,
        attr: "PDOK Netherlands 8cm"
      },
      {
        id: "ortho-ch-swisstopo",
        url: "https://wmts.geo.admin.ch/1.0.0/ch.swisstopo.swissimage/default/current/3857/{z}/{x}/{y}.jpeg",
        bounds: [5.9, 45.8, 10.6, 47.9],
        maxzoom: 20,
        attr: "swisstopo 10cm"
      }
    ];
    openNationalOrthos.forEach(cfg => {
      if (!map.getSource(cfg.id)) {
        map.addSource(cfg.id, {
          type: "raster",
          tiles: [cfg.url],
          tileSize: 256,
          bounds: cfg.bounds,
          minzoom: 13,
          maxzoom: cfg.maxzoom,
          attribution: cfg.attr
        });
      }
      if (!map.getLayer(`${cfg.id}-layer`)) {
        map.addLayer(
          {
            id: `${cfg.id}-layer`,
            type: "raster",
            source: cfg.id,
            minzoom: 13,
            maxzoom: 22,
            paint: { "raster-fade-duration": 0 }
          },
          anchorId
        );
      }
    });

    // 6. Global Urban Heat & Albedo Atlas (Zoom 0..13.5 so the WHOLE WORLD shows live impact)
    map.addSource("global-heat-atlas", {
      type: "geojson",
      data: GLOBAL_HEAT_ATLAS
    });

    map.addLayer({
      id: "global-heat-atlas-halos",
      type: "circle",
      source: "global-heat-atlas",
      minzoom: 0,
      maxzoom: 13.8,
      paint: {
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 1, 10, 6, 20, 11, 28, 13.8, 8],
        "circle-color": ["interpolate", ["linear"], ["coalesce", ["get", "tAmb"], 36], 30, "#e3a83b", 38, "#e3a83b", 44, "#ff7251"],
        "circle-opacity": ["interpolate", ["linear"], ["zoom"], 0, 0.28, 12, 0.24, 13.8, 0.0]
      }
    });

    map.addLayer({
      id: "global-heat-atlas-points",
      type: "circle",
      source: "global-heat-atlas",
      minzoom: 0,
      maxzoom: 13.8,
      paint: {
        "circle-radius": ["interpolate", ["linear"], ["zoom"], 1, 4.5, 6, 7.5, 11, 10, 13.8, 3],
        "circle-color": ["interpolate", ["linear"], ["coalesce", ["get", "albedo"], 0.23], 0.19, "#ff7251", 0.23, "#e3a83b", 0.27, "#8bd0d8"],
        "circle-stroke-width": 1.5,
        "circle-stroke-color": "#ffffff",
        "circle-opacity": ["interpolate", ["linear"], ["zoom"], 0, 0.95, 12.5, 0.85, 13.8, 0.0]
      }
    });

    map.addLayer({
      id: "global-heat-atlas-labels",
      type: "symbol",
      source: "global-heat-atlas",
      minzoom: 1.5,
      maxzoom: 13.5,
      layout: {
        "text-font": ["Noto Sans Regular"],
        "text-field": ["concat", ["get", "name"], "\nα ", ["to-string", ["get", "albedo"]], " · -", ["to-string", ["get", "relief"]], "°C"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 2, 10, 8, 12],
        "text-offset": [0, 1.5],
        "text-anchor": "top",
        "text-allow-overlap": false
      },
      paint: {
        "text-color": "#f3f1e9",
        "text-halo-color": "#090f1d",
        "text-halo-width": 1.5,
        "text-opacity": ["interpolate", ["linear"], ["zoom"], 1.5, 0.92, 12.5, 0.9, 13.5, 0.0]
      }
    });

    map.on("click", "global-heat-atlas-points", (e) => {
      if (!e.features || e.features.length === 0) return;
      e.originalEvent._handledBuilding = true;
      const p = e.features[0].properties;
      const coords = e.features[0].geometry.coordinates;
      applyClimateParams(Number(p.tAmb), Number(p.rhAmb), Number(p.iSolar), simParams.targetAlbedo);
      pendingExploreLabel = p.name;
      lastAnalyzedCenterKey = "";
      flyGoogleEarth(coords[0], coords[1], 16.0);
    });
    map.on("mouseenter", "global-heat-atlas-points", () => { map.getCanvas().style.cursor = "pointer"; });
    map.on("mouseleave", "global-heat-atlas-points", () => { map.getCanvas().style.cursor = ""; });

    map.addSource("bhubaneswar-data", {
      type: "geojson",
      data: buildingsGeoJSON
    });

    map.addLayer({
      id: "bhubaneswar-3d-buildings",
      type: "fill-extrusion",
      source: "bhubaneswar-data",
      minzoom: 12.5,
      paint: {
        "fill-extrusion-color": colorExpressions[currentMode],
        "fill-extrusion-height": ["+", ["coalesce", ["get", "height_m"], 6], 0.6],
        "fill-extrusion-base": 0,
        "fill-extrusion-opacity": 0.78
      }
    });

    map.addLayer({
      id: "bhubaneswar-building-borders",
      type: "line",
      source: "bhubaneswar-data",
      minzoom: 14.5,
      paint: {
        "line-color": "#1c1c1e",
        "line-width": 1.0,
        "line-opacity": 0.0
      }
    });

    map.addLayer({
      id: "bhubaneswar-highlight",
      type: "fill-extrusion",
      source: "bhubaneswar-data",
      minzoom: 14.5,
      filter: ["==", ["get", "building_id"], ""],
      paint: {
        "fill-extrusion-color": "#8bd0d8",
        "fill-extrusion-height": ["+", ["coalesce", ["get", "height_m"], 6], 2.4],
        "fill-extrusion-base": 0,
        "fill-extrusion-opacity": 0.0
      }
    });

    map.addLayer({
      id: "bhubaneswar-highlight-border",
      type: "line",
      source: "bhubaneswar-data",
      minzoom: 14.5,
      filter: ["==", ["get", "building_id"], ""],
      paint: {
        "line-color": "#8bd0d8",
        "line-width": 3.5,
        "line-opacity": 1.0
      }
    });

    map.addLayer({
      id: "bhubaneswar-building-labels",
      type: "symbol",
      source: "bhubaneswar-data",
      minzoom: 16.5,
      filter: ["has", "name"],
      layout: {
        "text-font": ["Noto Sans Regular"],
        "text-field": ["get", "name"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 16.5, 11, 19, 14],
        "text-max-width": 8,
        "text-anchor": "center",
        "text-allow-overlap": false
      },
      paint: {
        "text-color": "#ffffff",
        "text-halo-color": "rgba(15, 23, 42, 0.92)",
        "text-halo-width": 1.8
      }
    });

    map.on("click", "bhubaneswar-3d-buildings", (e) => {
      if (!e.features || e.features.length === 0) return;
      e.originalEvent._handledBuilding = true;
      const bId = e.features[0].properties.building_id;
      const feat = buildingsGeoJSON.features.find(f => f.properties.building_id === bId) || e.features[0];
      selectedBuildingFeature = feat;
      selectBuilding(feat.properties, true, [e.lngLat.lng, e.lngLat.lat]);
    });

    let activeMapPopup = null;

    // Click ANY terrain/map location — Open Location Inspector Popup or select underlying real building
    map.on("click", (e) => {
      if (window._openalbedoPinMode) {
        window._openalbedoPinMode = false;
        map.getCanvas().style.cursor = "";
        const pinBtn = document.getElementById("btn-pin-community");
        if (pinBtn) pinBtn.textContent = "Pin Location";
        if (window._openCommunityModalAt) {
          window._openCommunityModalAt(e.lngLat.lat, e.lngLat.lng);
        }
        return;
      }
      if (e.originalEvent && e.originalEvent._handledBuilding) return;

      const lng = e.lngLat.lng;
      const lat = e.lngLat.lat;

      // Remove previous popup if open
      if (activeMapPopup) {
        activeMapPopup.remove();
        activeMapPopup = null;
      }

      // Query if clicking near any existing rendered real 3D building
      const bboxTolerance = [[e.point.x - 6, e.point.y - 6], [e.point.x + 6, e.point.y + 6]];
      const queryLayers = ["bhubaneswar-3d-buildings", "building-3d", "building"].filter(id => Boolean(map.getLayer(id)));
      const hitFeatures = queryLayers.length > 0 ? map.queryRenderedFeatures(bboxTolerance, { layers: queryLayers }) : [];

      if (hitFeatures.length > 0) {
        const feat = hitFeatures[0];
        const bId = (feat.properties && feat.properties.building_id) || `BLD_${feat.id || "001"}`;
        const foundFeat = buildingsGeoJSON.features.find(f => f.properties.building_id === bId) || feat;
        selectedBuildingFeature = foundFeat;
        selectBuilding(foundFeat.properties || feat.properties, true, [lng, lat]);
        return;
      }

      if (map.getZoom() < 13.0) return;

      // Show sleek Location Inspector Popup
      const popupHtml = `
        <div style="display:flex; flex-direction:column; gap:6px; min-width:210px;">
          <div style="font-size:10px; font-weight:700; color:var(--accent-cyan); text-transform:uppercase; letter-spacing:0.5px;">Location Inspector</div>
          <div style="font-size:12px; font-weight:700; font-family:var(--font-mono);">${lat.toFixed(5)}° N, ${lng.toFixed(5)}° E</div>
          <div style="font-size:11px; color:var(--text-muted); line-height:1.45;">
            Ambient: <strong style="color:var(--text-main);">${simParams.tAmb} °C</strong> · RH: <strong style="color:var(--text-main);">${simParams.rhAmb}%</strong><br>
            Solar Irradiance: <strong style="color:var(--accent-emerald);">${simParams.iSolar} W/m²</strong>
          </div>
          <div style="display:flex; gap:6px; margin-top:4px;">
            <button id="btn-popup-scan" class="mode-btn" style="flex:1; padding:6px; text-align:center; font-size:11px; background:rgba(56,189,248,0.2); color:var(--accent-cyan); border-color:var(--accent-cyan);">
              Scan Viewport
            </button>
            <button id="btn-popup-pin" class="mode-btn" style="flex:1; padding:6px; text-align:center; font-size:11px; background:rgba(16,185,129,0.2); color:#a7f3d0; border-color:rgba(16,185,129,0.5);">
              Pin Landmark
            </button>
          </div>
        </div>
      `;

      activeMapPopup = new maplibregl.Popup({ closeButton: true, closeOnClick: true, maxWidth: "270px" })
        .setLngLat([lng, lat])
        .setHTML(popupHtml)
        .addTo(map);

      setTimeout(() => {
        const scanBtn = document.getElementById("btn-popup-scan");
        if (scanBtn) {
          scanBtn.addEventListener("click", () => {
            if (activeMapPopup) activeMapPopup.remove();
            lastAnalyzedCenterKey = "";
            smartAnalyzeViewport();
          });
        }
        const pinBtn = document.getElementById("btn-popup-pin");
        if (pinBtn) {
          pinBtn.addEventListener("click", () => {
            if (activeMapPopup) activeMapPopup.remove();
            if (window._openCommunityModalAt) {
              window._openCommunityModalAt(lat, lng);
            }
          });
        }
      }, 50);
    });

    map.on("mouseenter", "bhubaneswar-3d-buildings", () => {
      map.getCanvas().style.cursor = "pointer";
    });
    map.on("mouseleave", "bhubaneswar-3d-buildings", () => {
      map.getCanvas().style.cursor = "";
    });

    // OpenAlbedo Community Evolving Map Layer (user-pinned stores, colonies, schools, roofs)
    map.addSource("community-places", {
      type: "geojson",
      data: { type: "FeatureCollection", features: [] }
    });
    map.addLayer({
      id: "community-places-pins",
      type: "circle",
      source: "community-places",
      minzoom: 8,
      paint: {
        "circle-radius": 7,
        "circle-color": "#8ccf9b",
        "circle-stroke-width": 2,
        "circle-stroke-color": "#ffffff"
      }
    });
    map.addLayer({
      id: "community-places-labels",
      type: "symbol",
      source: "community-places",
      minzoom: 10,
      layout: {
        "text-font": ["Noto Sans Regular"],
        "text-field": ["concat", ["get", "name"], "\n(", ["get", "category"], ")"],
        "text-size": 11,
        "text-offset": [0, 1.4],
        "text-anchor": "top"
      },
      paint: {
        "text-color": "#a7f3d0",
        "text-halo-color": "#06101e",
        "text-halo-width": 1.6
      }
    });

    async function loadCommunityPlaces() {
      try {
        const r = await fetch("/api/v1/community/places");
        if (!r.ok) return;
        const fc = await r.json();
        if (map.getSource("community-places")) {
          map.getSource("community-places").setData(fc);
        }
      } catch (_) { }
    }
    window._refreshCommunityPlaces = loadCommunityPlaces;
    loadCommunityPlaces();

    // Auto-mount OpenAlbedo Sovereign Cloud/Self-Hosted PMTiles archive if configured
    (async function attachSovereignPMTiles() {
      try {
        const sr = await fetch("/api/v1/map/sovereign-status");
        if (!sr.ok) return;
        const st = await sr.json();
        if (st.hf_dataset_repo) {
          const hfRepoLink = document.getElementById("btn-hf-repo-link");
          if (hfRepoLink) hfRepoLink.href = `https://huggingface.co/datasets/${st.hf_dataset_repo}`;
        }
        const remoteUrl = (st.remote_pmtiles_url || "").trim();
        const localName = (st.pmtiles_archives && st.pmtiles_archives.length > 0) ? st.pmtiles_archives[0].name : "";
        const hfProxyPath = (st.hf_pmtiles_proxy_url || "").trim();
        const hfList = Array.isArray(st.hf_pmtiles_archives) ? st.hf_pmtiles_archives : [];
        const urlsToMount = [];
        if (remoteUrl) {
          urlsToMount.push({ id: "openalbedo-sovereign", url: remoteUrl });
        } else if (localName) {
          urlsToMount.push({ id: "openalbedo-sovereign", url: `${window.location.origin}/tiles/${localName}` });
        } else if (hfList.length > 0) {
          hfList.forEach((fname, idx) => {
            urlsToMount.push({ id: idx === 0 ? "openalbedo-sovereign" : `openalbedo-sovereign-${idx}`, url: `${window.location.origin}/tiles/hf/${fname}` });
          });
        } else if (hfProxyPath) {
          urlsToMount.push({ id: "openalbedo-sovereign", url: `${window.location.origin}${hfProxyPath}` });
        }
        if (urlsToMount.length === 0 || !window.pmtiles) return;

        urlsToMount.forEach(({ id: srcId, url: targetUrl }) => {
          if (map.getSource(srcId)) return;
          map.addSource(srcId, { type: "vector", url: `pmtiles://${targetUrl}` });
          if (!map.getLayer(`${srcId}-roads`)) {
            map.addLayer({
              id: `${srcId}-roads`,
              type: "line",
              source: srcId,
              "source-layer": "transportation",
              minzoom: 10,
              paint: {
                "line-color": "rgba(148, 163, 184, 0.38)",
                "line-width": ["interpolate", ["linear"], ["zoom"], 10, 0.6, 16, 2.4]
              }
            });
          }
          if (!map.getLayer(`${srcId}-places`)) {
            map.addLayer({
              id: `${srcId}-places`,
              type: "symbol",
              source: srcId,
              "source-layer": "place",
              minzoom: 6,
              layout: {
                "text-font": ["Noto Sans Regular"],
                "text-field": ["coalesce", ["get", "name:en"], ["get", "name"]],
                "text-size": ["interpolate", ["linear"], ["zoom"], 6, 10, 14, 15],
                "text-max-width": 8
              },
              paint: {
                "text-color": "#e2e8f0",
                "text-halo-color": "rgba(15, 23, 42, 0.85)",
                "text-halo-width": 1.2
              }
            });
          }
        });
      } catch (_) { }
    })();

    refreshCityMetrics();
    applyBasemapMode(activeBasemap);
    updateSolarSunLight(simParams.solarHour);
    if (guidePill) {
      guidePill.textContent = "Crystal-Clean World Map · Zoom into any neighborhood (14.5+) to inspect live house albedo";
    }
    if (hasDeepCenter) {
      pendingExploreLabel = initBid ? `Parcel ${initBid}` : `Location (${initLat.toFixed(4)}, ${initLon.toFixed(4)})`;
      lastAnalyzedCenterKey = "";
      smartAnalyzeViewport(pendingExploreLabel);
    }
  });

  // --- 6. Building Inspector Drawer & Live Satellite Calibration ---
  const drawer = document.getElementById("inspector-drawer");
  const satPreviewBox = document.getElementById("drawer-sat-preview");
  const btnCalibrateLive = document.getElementById("btn-calibrate-live");

  const drawerTitle = document.getElementById("drawer-building-name");
  let drawerOpener = null;

  function openDrawer(focusDrawer = true) {
    if (!drawer) return;
    if (!drawer.classList.contains("open")) {
      drawerOpener = document.activeElement;
    }
    drawer.classList.add("open");
    if (focusDrawer && drawerTitle) drawerTitle.focus({ preventScroll: true });
  }

  function closeDrawer() {
    if (!drawer) return;
    drawer.classList.remove("open");
    selectedBuildingId = null;
    if (map.getLayer("bhubaneswar-highlight")) {
      map.setFilter("bhubaneswar-highlight", ["==", ["get", "building_id"], ""]);
    }
    if (map.getLayer("bhubaneswar-highlight-border")) {
      map.setFilter("bhubaneswar-highlight-border", ["==", ["get", "building_id"], ""]);
    }
    const opener = drawerOpener;
    drawerOpener = null;
    if (opener && opener.isConnected && typeof opener.focus === "function" && !drawer.contains(opener)) {
      opener.focus({ preventScroll: true });
    }
  }

  document.getElementById("drawer-close").addEventListener("click", closeDrawer);

  function formatSolarHour(h) {
    const hrs = Math.floor(h);
    const mins = (h - hrs) >= 0.5 ? "30" : "00";
    return `${String(hrs).padStart(2, "0")}:${mins}`;
  }

  function updateSolarSunLight(hour) {
    const tNorm = Math.max(0.0, Math.min(1.0, (hour - 6.0) / 13.0));
    const azimuth = 92 + tNorm * 176; // East (~92 deg) -> South (180 deg) -> West (~268 deg)
    const zenith = 74 - 54 * Math.sin(Math.PI * tNorm);
    const isLowSun = hour < 8.5 || hour > 16.5;
    const sunColor = isLowSun ? "#e3a83b" : "#ffffff";
    const intensity = Math.max(0.28, 0.35 + 0.55 * Math.sin(Math.PI * tNorm));
    if (typeof map.setLight === "function") {
      try {
        map.setLight({
          anchor: "map",
          color: sunColor,
          intensity: intensity,
          position: [1.5, azimuth, zenith]
        });
      } catch (_) { }
    }
  }

  function renderThermalCutaway(props) {
    if (!props) return;
    lastSelectedProps = props;
    const isCool = cutawayViewMode === "cool";
    const activeAlb = isCool ? (props.albedo_cool || simParams.targetAlbedo) : (props.albedo_base || 0.23);
    const activeTin = isCool ? props.t_in_cool : props.t_in_base;
    const activeTwb = isCool ? props.t_wb_cool : props.t_wb_base;

    // Position SVG sun according to solarHour (6 AM left -> 14:00 high center -> 19:00 right)
    const tNorm = Math.max(0.0, Math.min(1.0, (simParams.solarHour - 6.0) / 13.0));
    const sunX = 36 + tNorm * 228;
    const sunY = 40 - 24 * Math.sin(Math.PI * tNorm);
    const sunEl = document.getElementById("cutaway-sun");
    if (sunEl) {
      sunEl.setAttribute("cx", sunX.toFixed(1));
      sunEl.setAttribute("cy", sunY.toFixed(1));
    }
    const rayGroup = document.getElementById("cutaway-sun-rays");
    if (rayGroup) {
      const rays = rayGroup.querySelectorAll("line");
      const targets = [115, 150, 185];
      rays.forEach((ln, idx) => {
        ln.setAttribute("x1", sunX.toFixed(1));
        ln.setAttribute("y1", (sunY + 6).toFixed(1));
        ln.setAttribute("x2", targets[idx]);
        ln.setAttribute("y2", "54");
      });
    }

    const reflectGroup = document.getElementById("cutaway-reflect-rays");
    if (reflectGroup) {
      reflectGroup.setAttribute("opacity", isCool ? "0.95" : Math.min(0.8, activeAlb + 0.1).toFixed(2));
      reflectGroup.setAttribute("stroke-width", isCool ? "2.6" : "1.5");
    }

    const slabEl = document.getElementById("cutaway-slab");
    const slabLbl = document.getElementById("cutaway-slab-label");
    if (slabEl && slabLbl) {
      slabEl.setAttribute("fill", isCool ? "#f3f1e9" : "#48484a");
      slabLbl.setAttribute("fill", isCool ? "#1c1c1e" : "#f3f1e9");
      slabLbl.textContent = `α = ${Number(activeAlb).toFixed(2)} ${isCool ? "COOL COATED ROOF" : "BASELINE ROOF"}`;
    }

    const fluxEl = document.getElementById("cutaway-heat-flux");
    if (fluxEl) {
      fluxEl.setAttribute("opacity", isCool ? "0.22" : "0.95");
      fluxEl.setAttribute("stroke", isCool ? "#8bd0d8" : "#ff7251");
    }

    const gTop = document.getElementById("grad-top");
    const gBot = document.getElementById("grad-bot");
    if (gTop && gBot) {
      if (activeTin >= 45.0) {
        gTop.setAttribute("stop-color", "#ff7251"); gTop.setAttribute("stop-opacity", "0.62");
        gBot.setAttribute("stop-color", "#e3a83b"); gBot.setAttribute("stop-opacity", "0.20");
      } else if (activeTin >= 36.0) {
        gTop.setAttribute("stop-color", "#e3a83b"); gTop.setAttribute("stop-opacity", "0.45");
        gBot.setAttribute("stop-color", "#e3a83b"); gBot.setAttribute("stop-opacity", "0.14");
      } else {
        gTop.setAttribute("stop-color", "#8ccf9b"); gTop.setAttribute("stop-opacity", "0.45");
        gBot.setAttribute("stop-color", "#8bd0d8"); gBot.setAttribute("stop-opacity", "0.16");
      }
    }

    const tempTxt = document.getElementById("cutaway-room-temp");
    const badgeTxt = document.getElementById("cutaway-room-badge");
    if (tempTxt && badgeTxt) {
      tempTxt.textContent = `${activeTin} °C (${isCool ? `-${props.relief_t_in} °C Cooler` : "Indoor Peak"})`;
      const warn = activeTwb >= 32.0 ? "LETHAL WET-BULB RISK" : (activeTwb >= 28.5 ? "HEAT STRESS" : "THERMAL COMFORT");
      badgeTxt.textContent = `Room Twb ${activeTwb} °C · ${warn}`;
    }
  }

  async function loadStreetContextPhoto(lat, lon) {
    const imgEl = document.getElementById("drawer-street-img");
    const capEl = document.getElementById("drawer-street-caption");
    if (!imgEl || !capEl) return;
    imgEl.style.display = "none";
    capEl.textContent = "Checking Panoramax & Wikimedia Commons nearby...";
    try {
      const resp = await fetch(`/api/v1/explore/streetview?lat=${lat.toFixed(5)}&lon=${lon.toFixed(5)}`);
      if (!resp.ok) throw new Error("lookup skipped");
      const data = await resp.json();
      if (data.available && data.image_url) {
        imgEl.src = data.image_url;
        imgEl.style.display = "block";
        capEl.textContent = `${data.source}: ${data.title}`;
      } else {
        capEl.textContent = "No crowdsourced ground photo mapped here yet — use 'Overlay 5cm Campus / Drone Photo' to attach local aerial imagery.";
      }
    } catch (_) {
      capEl.textContent = "Street photo check unavailable offline.";
    }
  }

  document.querySelectorAll(".cutaway-tab").forEach(tab => {
    tab.addEventListener("click", () => {
      syncActive(document.querySelectorAll(".cutaway-tab"), tab);
      cutawayViewMode = tab.getAttribute("data-cview") || "base";
      renderThermalCutaway(lastSelectedProps);
    });
  });

  function selectBuilding(props, resetSatPreview = false, centroidCoords = null, focusDrawer = true) {
    selectedBuildingId = props.building_id;
    if (map.getLayer("bhubaneswar-highlight")) {
      map.setFilter("bhubaneswar-highlight", ["==", ["get", "building_id"], props.building_id]);
    }
    if (map.getLayer("bhubaneswar-highlight-border")) {
      map.setFilter("bhubaneswar-highlight-border", ["==", ["get", "building_id"], props.building_id]);
    }
    if (centroidCoords && Array.isArray(centroidCoords) && centroidCoords.length === 2) {
      const target = {
        center: centroidCoords,
        zoom: Math.max(map.getZoom(), 18.8),
        pitch: 64,
        bearing: -24
      };
      if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
        map.jumpTo(target);
      } else {
        map.easeTo({ ...target, duration: 950, essential: true });
      }
    }

    if (resetSatPreview) {
      if (satPreviewBox) satPreviewBox.classList.remove("visible");
      if (btnCalibrateLive) {
        btnCalibrateLive.disabled = false;
        btnCalibrateLive.textContent = "Calibrate Live from Space (ESRI 30cm + Sentinel-2)";
      }
      cutawayViewMode = "base";
      const bTab = document.getElementById("btn-cutaway-base");
      syncActive(document.querySelectorAll(".cutaway-tab"), bTab);
      if (centroidCoords) {
        loadStreetContextPhoto(centroidCoords[1], centroidCoords[0]);
      }
    }

    const setTxt = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
    setTxt("drawer-building-tag", props.building_id || "BLD_UNKNOWN");
    setTxt("drawer-building-name", props.name || props.building_id || "Unnamed Building");
    setTxt("drawer-typology", props.typology || "Building");
    setTxt("drawer-material", props.material || "Reinforced Concrete Slab");

    setTxt("drawer-t-in-base", `${props.t_in_base != null ? props.t_in_base : "--"} °C`);
    setTxt("drawer-t-in-cool", `${props.t_in_cool != null ? props.t_in_cool : "--"} °C (-${props.relief_t_in != null ? props.relief_t_in : "0.0"} °C)`);
    setTxt("drawer-t-wb-base", `${props.t_wb_base != null ? props.t_wb_base : "--"} °C`);
    setTxt("drawer-t-wb-cool", `${props.t_wb_cool != null ? props.t_wb_cool : "--"} °C (-${props.relief_t_wb != null ? props.relief_t_wb : "0.0"} °C)`);
    setTxt("drawer-svf", props.svf != null ? props.svf : "--");
    setTxt("drawer-u-val", `${props.u_mat != null ? props.u_mat : "3.2"} W/m²K`);
    setTxt("drawer-t-night-8pm", `${props.t_night_8pm != null ? props.t_night_8pm : (Number(props.t_in_base || 57.8) - 8.5).toFixed(1)} °C`);

    setTxt("drawer-action-type", props.action_type || "Evaluation");
    setTxt("drawer-coating", props.recommended_intervention || "Standard Cool Coating");
    setTxt("drawer-rationale", props.action_rationale || "Open sky view permits cool-roof mitigation.");

    const econHost = document.getElementById("drawer-economic-savings");
    if (econHost) {
      econHost.replaceChildren();
      const rows = [
        ["Effective Cool Area", props.effective_cool_area_m2 != null ? `${props.effective_cool_area_m2} m²` : "--"],
        ["Annual Energy Savings", props.annual_savings_usd != null ? `$${Number(props.annual_savings_usd).toFixed(0)}/yr` : "--"],
        ["Carbon Offset", props.carbon_credits_tco2e != null ? `${Number(props.carbon_credits_tco2e).toFixed(2)} tCO₂e/yr` : "--"],
        ["Simple Payback", props.payback_years != null && Number.isFinite(Number(props.payback_years)) ? `${Number(props.payback_years).toFixed(1)} yrs` : "--"],
        ["ISO 7243 Heat Risk", props.iso_7243_risk_category || "--"],
        ["ASHRAE 55 Status", props.ashrae_compliance_status || "--"],
        ["Albedo Source", props.albedo_source || "--"],
      ];
      const grid = document.createElement("div");
      grid.className = "stat-grid";
      grid.style.marginBottom = "10px";
      rows.forEach(([label, val]) => {
        const card = document.createElement("div");
        card.className = "stat-card";
        const t = document.createElement("div");
        t.className = "stat-title";
        t.textContent = label;
        const v = document.createElement("div");
        v.className = "stat-number";
        v.style.fontSize = "13px";
        v.textContent = val;
        card.appendChild(t);
        card.appendChild(v);
        grid.appendChild(card);
      });
      econHost.appendChild(grid);
    }

    // 3-Tiered Physics-Calculated CRIMS Scenarios (No Fabricated Pricing)
    const tiers = computeClientCrimsTiers(props);
    if (tiers[0]) {
      setTxt("tier-1-flux", `${tiers[0].fluxRej} W/m² rejected`);
      setTxt("tier-1-mat", tiers[0].desc);
      setTxt("tier-1-relief", `Indoor Temp Drops to ${tiers[0].tIn} °C (-${tiers[0].drop} °C)`);
    }
    if (tiers[1]) {
      setTxt("tier-2-flux", `${tiers[1].fluxRej} W/m² rejected`);
      setTxt("tier-2-mat", tiers[1].desc);
      setTxt("tier-2-relief", `Indoor Temp Drops to ${tiers[1].tIn} °C (-${tiers[1].drop} °C)`);
    }
    if (tiers[2]) {
      setTxt("tier-3-flux", `${tiers[2].fluxRej} W/m² rejected`);
      setTxt("tier-3-mat", tiers[2].desc);
      setTxt("tier-3-relief", `Indoor Temp Drops to ${tiers[2].tIn} °C (-${tiers[2].drop} °C)`);
    }

    renderThermalCutaway(props);
    openDrawer(focusDrawer);
  }

  async function runLiveCalibration(featOverride = null) {
    const targetId = featOverride ? featOverride.properties.building_id : selectedBuildingId;
    if (!targetId) return;
    const feat = featOverride || buildingsGeoJSON.features.find(f => f.properties.building_id === targetId) || selectedBuildingFeature;
    if (!feat || !feat.geometry) return;

    if (btnCalibrateLive) {
      btnCalibrateLive.disabled = true;
      btnCalibrateLive.textContent = "Fetching 30cm ESRI + Live Sentinel-2...";
    }

    try {
      const resp = await fetch("/api/v1/calibrate/building", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          building_id: feat.properties.building_id || targetId,
          geometry: feat.geometry,
          height_m: (feat.properties && feat.properties.height_m) || 6.0,
          street_width_m: (feat.properties && feat.properties.street_width_m) || 12.0,
          override_material: null,
          t_amb: simParams.tAmb,
          rh_amb: simParams.rhAmb,
          i_solar: simParams.iSolar
        })
      });

      if (!resp.ok) {
        if (resp.status === 401) {
          throw new Error("Sign in at /signin to run live satellite calibration.");
        }
        if (resp.status === 403) {
          throw new Error("Municipal officer session required for live satellite calibration.");
        }
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.detail || `HTTP ${resp.status}`);
      }

      const cal = await resp.json();
      const sim = cal.simulation;

      // Update building properties in memory & map using live CNN + SH-CC + CRIMS
      feat.properties = feat.properties || {};
      feat.properties.building_id = targetId;
      feat.properties.material = sim.material;
      feat.properties.recommended_intervention = sim.recommended_intervention;
      feat.properties.albedo_base = cal.calibrated_albedo;
      feat.properties.t_in_base = parseFloat(sim.baseline_indoor_temp_c.toFixed(1));
      feat.properties.t_in_cool = parseFloat(sim.post_retrofit_indoor_temp_c.toFixed(1));
      feat.properties.t_wb_base = parseFloat(sim.baseline_indoor_wet_bulb_c.toFixed(1));
      feat.properties.t_wb_cool = parseFloat(sim.post_retrofit_indoor_wet_bulb_c.toFixed(1));
      feat.properties.relief_t_in = parseFloat(sim.indoor_dry_bulb_relief_c.toFixed(1));
      feat.properties.relief_t_wb = parseFloat(sim.indoor_wet_bulb_relief_c.toFixed(1));

      if (map.getSource("bhubaneswar-data")) {
        map.getSource("bhubaneswar-data").setData(buildingsGeoJSON);
      }

      // Render real 30cm satellite crop & calibration diagnostics
      const imgEl = document.getElementById("drawer-sat-img");
      if (imgEl && cal.patch_png_base64) imgEl.src = `data:image/png;base64,${cal.patch_png_base64}`;
      const setSatTxt = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
      setSatTxt("drawer-sat-mode", cal.sentinel2_available ? "S2 L2A + ESRI 30cm" : "ESRI 30cm Linear");
      setSatTxt("drawer-sat-albedo", cal.calibrated_albedo.toFixed(3));
      setSatTxt("drawer-sat-lum", cal.uncalibrated_rgb_luminance.toFixed(3));
      setSatTxt("drawer-sat-shadow", `${(cal.shadow_fraction * 100).toFixed(1)}%`);
      setSatTxt("drawer-sat-s2", cal.sentinel2_care_albedo !== null ? cal.sentinel2_care_albedo.toFixed(3) : "Offline/Fallback");
      const cnnConf = (sim.material_confidence * 100).toFixed(1);
      setSatTxt("drawer-sat-note", `CNN: ${sim.material} (${cnnConf}%). ${cal.diagnostic_note}`);

      if (satPreviewBox) satPreviewBox.classList.add("visible");
      selectBuilding(feat.properties, false);
      refreshCityMetrics();
      setStatus(`Calibrated ${targetId} (${cal.sentinel2_available ? "S2 L2A + ESRI 30cm" : "ESRI 30cm"}).`);
      scheduleStatusClear(4500);
    } catch (err) {
      setStatus(err.message || "Calibration failed.", true);
      const noteEl = document.getElementById("drawer-sat-note");
      if (noteEl) noteEl.textContent = `Calibration error: ${err.message}`;
      if (satPreviewBox) satPreviewBox.classList.add("visible");
    } finally {
      if (btnCalibrateLive) {
        btnCalibrateLive.disabled = false;
        btnCalibrateLive.textContent = "Calibrate live from space";
      }
    }
  }

  if (btnCalibrateLive) btnCalibrateLive.addEventListener("click", () => runLiveCalibration());

  // --- 6b. Basemap Switcher (Street 3D Map vs Satellite Hybrid) ---
  const basemapButtons = document.querySelectorAll(".basemap-btn");
  basemapButtons.forEach(btn => {
    btn.addEventListener("click", () => {
      syncActive(basemapButtons, btn);
      applyBasemapMode(btn.getAttribute("data-basemap") || (btn.id === "btn-basemap-sat" ? "sat" : "map"));
    });
  });

  // --- 7. Mode & Scenario Filtering ---
  const modeButtons = document.querySelectorAll("[data-mode]");
  modeButtons.forEach(btn => {
    btn.addEventListener("click", () => {
      syncActive(modeButtons, btn);
      currentMode = btn.getAttribute("data-mode");
      if (map.getLayer("bhubaneswar-3d-buildings")) {
        map.setPaintProperty("bhubaneswar-3d-buildings", "fill-extrusion-color", colorExpressions[currentMode]);
      }
      updateLegend(currentMode);
    });
  });

  const scenarioCards = document.querySelectorAll(".scenario-card");
  scenarioCards.forEach(card => {
    card.addEventListener("click", () => {
      syncActive(scenarioCards, card);
      currentScenario = card.getAttribute("data-scenario");
      if (map.getLayer("bhubaneswar-3d-buildings")) {
        if (currentScenario === "all") {
          map.setFilter("bhubaneswar-3d-buildings", null);
        } else {
          const scenNum = parseInt(currentScenario, 10);
          map.setFilter("bhubaneswar-3d-buildings", ["==", ["get", "scenario"], scenNum]);
        }
      }
      refreshCityMetrics();
    });
  });

  // --- 8. In-Browser Psychrometric & CRIMS Recalculation ---
  function ardenBuckSatVapor(tCelsius) {
    const exponent = (18.678 - (tCelsius / 234.5)) * (tCelsius / (257.14 + tCelsius));
    return 0.61121 * Math.exp(exponent);
  }

  function stullWetBulb(tCelsius, rhPercent) {
    const t = Number(tCelsius) || 0;
    const rh = Math.max(0.0, Math.min(100.0, Number(rhPercent) || 0));
    const term1 = t * Math.atan(0.151977 * Math.sqrt(rh + 8.313659));
    const term2 = Math.atan(t + rh);
    const term3 = -Math.atan(rh - 1.676331);
    const term4 = 0.00391838 * Math.pow(rh, 1.5) * Math.atan(0.023101 * rh);
    const term5 = -4.686035;
    return Math.min(t, term1 + term2 + term3 + term4 + term5);
  }

  // Exact psychrometric wet-bulb (ASHRAE Fundamentals 2017 ch. 1 eq. 33), sea level.
  // Same safeguarded Newton solver as the Python engine; Stull is only the start value.
  function exactWetBulb(tCelsius, rhPercent) {
    const t = Number(tCelsius) || 0;
    const rh = Math.max(0.0, Math.min(100.0, Number(rhPercent) || 0));
    const p = 101.325;
    if (rh >= 100.0) return t;
    const e = (rh / 100.0) * ardenBuckSatVapor(t);
    if (e >= p) return t;
    const w = 0.621945 * e / (p - e);
    const resid = (tw) => {
      const esW = ardenBuckSatVapor(tw);
      const ws = 0.621945 * esW / Math.max(1e-6, p - esW);
      return ((2501.0 - 2.326 * tw) * ws - 1.006 * (t - tw)) / (2501.0 + 1.86 * t - 4.186 * tw) - w;
    };
    let lo = -60.0;
    let hi = t;
    let tw = Math.min(hi, Math.max(lo, stullWetBulb(t, Math.max(1.0, rh))));
    for (let i = 0; i < 40; i += 1) {
      const f = resid(tw);
      if (f > 0) hi = tw; else lo = tw;
      const d = (resid(tw + 1e-4) - f) / 1e-4;
      let nxt = d > 0 ? tw - f / d : 0.5 * (lo + hi);
      if (!(nxt >= lo && nxt <= hi)) nxt = 0.5 * (lo + hi);
      if (Math.abs(nxt - tw) < 1e-9) { tw = nxt; break; }
      tw = nxt;
    }
    return Math.min(t, tw);
  }

  function evalSingleCrims(p, albCoolOverride = null, iSolarScale = 1.0) {
    const tAmb = simParams.tAmb;
    const rhAmb = simParams.rhAmb;
    const hourNorm = Math.max(0.0, Math.min(1.0, (simParams.solarHour - 5.5) / 13.5));
    const diurnalScale = Math.max(0.10, Math.sin(Math.PI * hourNorm) / 0.917);
    const iSolar = simParams.iSolar * diurnalScale;

    const area = Math.max(12.0, Number(p.area_m2) || 50.0);
    const rawH = Number(p.height_m) || 6.0;
    const storyH = rawH <= 3.5 ? Math.max(2.4, rawH) : Math.min(4.0, Math.max(2.4, rawH / Math.max(1.0, Math.round(rawH / 3.0))));
    const cosTheta = p.cos_theta_z || 0.94;
    const uMat = Number(p.u_mat) || 3.2;
    const svfRaw = Number(p.svf);
    const svf = Number.isFinite(svfRaw) ? Math.max(0, Math.min(1, svfRaw)) : 1.0;
    const hEffExt = 10.5 + svf * 5.2;
    const uAssembly = 1.0 / (1.0 / hEffExt + 1.0 / uMat + 1.0 / 8.29);

    const gVent = (1200.0 / 3600.0) * 3.0 * storyH;
    const gEnv = 2.4 * (4.0 * Math.sqrt(area) * storyH) / Math.max(1.0, area) + 1.2;
    const gLoss = gEnv + gVent;
    const piMs = uAssembly / (uAssembly + gLoss);

    const albBase = Number(p.albedo_base) || 0.22;
    const qAbsBase = (1.0 - albBase) * iSolar * cosTheta;
    const tInBase = tAmb + piMs * (qAbsBase / hEffExt);
    const eSatAmb = ardenBuckSatVapor(tAmb);
    const rhInBase = Math.max(1.0, Math.min(100.0, rhAmb * (eSatAmb / ardenBuckSatVapor(tInBase))));
    const tWbBase = exactWetBulb(tInBase, rhInBase);

    const isProtected = p.is_canyon_gated || p.material === "High-Albedo / Cool Membrane" || p.material === "Green / Vegetated Roof";
    const effCool = (albCoolOverride !== null)
      ? Math.max(albBase, albCoolOverride)
      : (isProtected ? albBase : simParams.targetAlbedo);

    const qAbsCool = (1.0 - effCool) * (iSolar * iSolarScale) * cosTheta;
    const tInCool = tAmb + piMs * (qAbsCool / hEffExt);
    const rhInCool = Math.max(1.0, Math.min(100.0, rhAmb * (eSatAmb / ardenBuckSatVapor(tInCool))));
    const tWbCool = exactWetBulb(tInCool, rhInCool);

    return {
      tInBase,
      tWbBase,
      tInCool,
      tWbCool,
      dropIn: Math.max(0.0, tInBase - tInCool),
      fluxRej: Math.max(0, Math.round((effCool - albBase) * (iSolar * iSolarScale) * cosTheta + (1.0 - iSolarScale) * iSolar * cosTheta)),
    };
  }

  function computeClientCrimsTiers(props) {
    const albBase = Number(props.albedo_base) || 0.22;
    const isProtected = Boolean(props.is_canyon_gated) || props.material === "Green / Vegetated Roof";
    const t1 = evalSingleCrims(props, isProtected ? albBase : Math.max(albBase, 0.72), 1.0);
    const t2 = evalSingleCrims(props, isProtected ? albBase : Math.max(albBase, 0.80), 1.0);
    const t3 = evalSingleCrims(props, Math.max(albBase, 0.65), 0.70);
    return [
      {
        desc: isProtected
          ? "Reflective coating gated in narrow canyon / green roof — evaluate shaded canopy"
          : "2-Coat Elastomeric Reflective Acrylic (Target α = 0.72)",
        tIn: t1.tInCool.toFixed(1),
        drop: t1.dropIn.toFixed(1),
        fluxRej: t1.fluxRej,
      },
      {
        desc: isProtected
          ? "Canyon glare-safe matte high-emissivity surface preservation"
          : "Aliphatic Polyurethane High-SRI Barrier (Target α = 0.80)",
        tIn: t2.tInCool.toFixed(1),
        drop: t2.dropIn.toFixed(1),
        fluxRej: t2.fluxRej,
      },
      {
        desc: "Ventilated Shade Pergola / Vegetated Cool Terrace (30% direct solar block)",
        tIn: t3.tInCool.toFixed(1),
        drop: t3.dropIn.toFixed(1),
        fluxRej: t3.fluxRej,
      },
    ];
  }

  let crimsRafId = 0;

  function recalculateCRIMS() {
    buildingsGeoJSON.features.forEach(f => {
      const p = f.properties;
      const res = evalSingleCrims(p, null, 1.0);
      p.t_in_base = parseFloat(res.tInBase.toFixed(1));
      p.t_in_cool = parseFloat(res.tInCool.toFixed(1));
      p.t_wb_base = parseFloat(res.tWbBase.toFixed(1));
      p.t_wb_cool = parseFloat(res.tWbCool.toFixed(1));
      p.relief_t_in = parseFloat((res.tInBase - res.tInCool).toFixed(1));
      p.relief_t_wb = parseFloat((res.tWbBase - res.tWbCool).toFixed(1));
      p.exceedance_base = res.tWbBase > 32.0;
      p.exceedance_cool = res.tWbCool > 32.0;

      if (selectedBuildingId === p.building_id) {
        selectBuilding(p, false, null, false);
      }
    });

    if (map.getSource("bhubaneswar-data")) {
      map.getSource("bhubaneswar-data").setData(buildingsGeoJSON);
    }

    refreshCityMetrics();
  }

  function scheduleRecalculateCRIMS() {
    if (crimsRafId) return;
    crimsRafId = window.requestAnimationFrame(() => {
      crimsRafId = 0;
      recalculateCRIMS();
    });
  }

  function refreshCityMetrics() {
    const allFeatures = buildingsGeoJSON.features;
    const scen1Count = allFeatures.filter(f => f.properties.scenario === 1).length;
    const scen2Count = allFeatures.filter(f => f.properties.scenario === 2).length;
    const scen3Count = allFeatures.filter(f => f.properties.scenario === 3).length;

    const setMetric = (id, val) => { const el = document.getElementById(id); if (el) el.textContent = val; };
    setMetric("count-scen-all", `${allFeatures.length} Buildings`);
    setMetric("count-scen-1", `${scen1Count}`);
    setMetric("count-scen-2", `${scen2Count}`);
    setMetric("count-scen-3", `${scen3Count}`);

    let visibleFeatures = allFeatures;
    if (currentScenario !== "all") {
      const scenNum = parseInt(currentScenario, 10);
      visibleFeatures = allFeatures.filter(f => f.properties.scenario === scenNum);
    }

    if (visibleFeatures.length === 0) {
      setMetric("metric-buildings-count", "0 Buildings");
      setMetric("metric-relief", "-0.0 °C");
      return;
    }

    let sumAlbedo = 0;
    let sumRelief = 0;
    visibleFeatures.forEach(f => {
      sumAlbedo += Number(f.properties.albedo_base) || 0.22;
      sumRelief += Number(f.properties.relief_t_in) || 0;
    });

    setMetric("metric-buildings-count", `${visibleFeatures.length} Buildings`);
    setMetric("metric-mean-albedo", (sumAlbedo / visibleFeatures.length).toFixed(2));
    setMetric("metric-solar", `${simParams.iSolar} W/m²`);
    setMetric("metric-relief", `-${(sumRelief / visibleFeatures.length).toFixed(1)} °C`);
  }

  // --- 9. Live Global Vector + Overture Exploration (Zero API Keys Worldwide) ---
  const guidePill = document.getElementById("map-guide-pill");

  function isInsideBhubaneswar(center) {
    return (
      center.lng >= BHUBANESWAR_BBOX[0] &&
      center.lng <= BHUBANESWAR_BBOX[2] &&
      center.lat >= BHUBANESWAR_BBOX[1] &&
      center.lat <= BHUBANESWAR_BBOX[3]
    );
  }

  function applyEvaluatedGeoJSON(geojson, cityLabel) {
    buildingsGeoJSON = geojson;
    selectedBuildingId = null;
    selectedBuildingFeature = null;
    closeDrawer();

    if (map.getSource("bhubaneswar-data")) {
      map.getSource("bhubaneswar-data").setData(buildingsGeoJSON);
    }
    if (map.getLayer("bhubaneswar-highlight")) {
      map.setFilter("bhubaneswar-highlight", ["==", ["get", "building_id"], ""]);
    }

    currentScenario = "all";
    const cardAll = document.getElementById("card-scen-all");
    syncActive(scenarioCards, cardAll || null);
    if (map.getLayer("bhubaneswar-3d-buildings")) {
      map.setFilter("bhubaneswar-3d-buildings", null);
    }

    const cityBadge = document.getElementById("active-city-badge");
    if (cityBadge) cityBadge.textContent = `Global Engine · ${cityLabel}`;
    refreshCityMetrics();

    if (initBid) {
      const targetFeat = (geojson.features || []).find(f => f.properties && f.properties.building_id === initBid);
      if (targetFeat) {
        selectedBuildingFeature = targetFeat;
        selectBuilding(targetFeat.properties, true);
      }
    }
  }

  async function loadViewportBuildings(bbox, cityLabel, source = "overture") {
    if (exploreInFlight) return;
    exploreInFlight = true;
    setStatus(`Calibrating Space Pixels (ESRI 30cm + Sentinel-2) for ${cityLabel}...`, false, true);
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), 45000);
    try {
      const resp = await fetch("/api/v1/explore/area", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        signal: controller.signal,
        body: JSON.stringify({
          min_lon: bbox[0],
          min_lat: bbox[1],
          max_lon: bbox[2],
          max_lat: bbox[3],
          t_amb: simParams.tAmb,
          rh_amb: simParams.rhAmb,
          i_solar: simParams.iSolar,
          target_albedo: simParams.targetAlbedo,
          max_buildings: source === "overture" ? 1200 : 300,
          source: source,
          solar_hour: simParams.solarHour,
          use_live_sentinel2: true
        })
      });

      if (!resp.ok) {
        if (resp.status === 401) {
          throw new Error("Sign in at /signin to run live satellite calibration.");
        }
        if (resp.status === 403) {
          throw new Error("Municipal officer session required for live satellite calibration.");
        }
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.detail || `HTTP ${resp.status}`);
      }

      const geojson = await resp.json();
      applyEvaluatedGeoJSON(geojson, cityLabel);
      const s2Info = (geojson.meta && geojson.meta.sentinel2_live && geojson.meta.sentinel2_date)
        ? ` · Live S2 ${geojson.meta.sentinel2_date.slice(0, 10)}`
        : "";
      setStatus(`Loaded ${geojson.features.length} buildings in ${cityLabel}${s2Info}.`);
      scheduleStatusClear(4500);
    } catch (err) {
      if (err && err.name === "AbortError") return;
      setStatus("Click any building on the map to inspect its albedo & heat stress.", false);
    } finally {
      clearTimeout(timer);
      exploreInFlight = false;
    }
  }

  async function analyzeVectorViewport(cityLabel) {
    const queryLayers = ["building-3d", "building"].filter(id => Boolean(map.getLayer(id)));
    if (queryLayers.length === 0) return false;

    const rendered = map.queryRenderedFeatures({ layers: queryLayers });
    const dedup = new Map();

    for (const f of rendered) {
      if (!f.geometry || (f.geometry.type !== "Polygon" && f.geometry.type !== "MultiPolygon")) continue;
      const ring = f.geometry.type === "Polygon"
        ? (f.geometry.coordinates && f.geometry.coordinates[0])
        : (f.geometry.coordinates && f.geometry.coordinates[0] && f.geometry.coordinates[0][0]);
      if (!ring || ring.length < 4) continue;

      const anchor = `${ring[0][0].toFixed(5)}_${ring[0][1].toFixed(5)}`;
      if (dedup.has(anchor)) continue;

      const props = f.properties || {};
      const hVal = Number(props.render_height || props.height || 6.2);
      const bId = `ofm_${f.id != null ? f.id : dedup.size}_${dedup.size}`;

      dedup.set(anchor, {
        building_id: bId,
        height_m: isFinite(hVal) && hVal >= 2.5 ? hVal : 6.2,
        name: props.name || null,
        geometry: f.geometry
      });

      if (dedup.size >= 320) break;
    }

    if (dedup.size < 1) return false;

    if (exploreInFlight) return true;
    exploreInFlight = true;
    setStatus(`Calibrating ${dedup.size} Parcels from Space for ${cityLabel}...`, false, true);
    try {
      const resp = await fetch("/api/v1/explore/vector-batch", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          features: Array.from(dedup.values()),
          t_amb: simParams.tAmb,
          rh_amb: simParams.rhAmb,
          i_solar: simParams.iSolar,
          target_albedo: simParams.targetAlbedo,
          solar_hour: simParams.solarHour,
          use_live_sentinel2: true
        })
      });
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
      const geojson = await resp.json();
      if (!geojson.features || geojson.features.length === 0) return false;

      applyEvaluatedGeoJSON(geojson, cityLabel);
      const s2Info = (geojson.meta && geojson.meta.sentinel2_live && geojson.meta.sentinel2_date)
        ? ` · Live S2 ${geojson.meta.sentinel2_date.slice(0, 10)}`
        : "";
      setStatus(`Evaluated ${geojson.features.length} buildings in ${cityLabel}${s2Info}.`);
      scheduleStatusClear(4500);
      return true;
    } catch (err) {
      return false;
    } finally {
      exploreInFlight = false;
    }
  }

  async function smartAnalyzeViewport(cityLabel = null) {
    const center = map.getCenter();
    const zoom = map.getZoom();
    const label = cityLabel || pendingExploreLabel || `Area (${center.lat.toFixed(3)}, ${center.lng.toFixed(3)})`;

    if (zoom < 14.5) {
      const zoomHint = "Zoom into a neighborhood (14.5+) to evaluate live rooftop albedo.";
      if (guidePill) {
        guidePill.textContent = `Crystal-Clean World Map · ${zoomHint}`;
      }
      setStatus(zoomHint);
      scheduleStatusClear(4000);
      return;
    }

    if (guidePill) {
      guidePill.textContent = `Showing 3D Rooftop Albedo & Indoor Heat Stress · ${label} · Click any house to inspect`;
    }

    if (isInsideBhubaneswar(center)) {
      const bounds = map.getBounds();
      const bbox = [bounds.getWest(), bounds.getSouth(), bounds.getEast(), bounds.getNorth()];
      await loadViewportBuildings(bbox, label, "overture");
      return;
    }

    // Outside Bhubaneswar: instant vector preview if dense, + Unified World Tile (Google+Microsoft+OSM)
    const bounds = map.getBounds();
    const bbox = [bounds.getWest(), bounds.getSouth(), bounds.getEast(), bounds.getNorth()];
    const okVector = await analyzeVectorViewport(label);
    if (!okVector || buildingsGeoJSON.features.length < 15) {
      await loadViewportBuildings(bbox, label, "overture");
    }
  }

  map.on("moveend", () => {
    if (isOrbitalFlying) return;
    clearTimeout(moveDebounceTimer);
    moveDebounceTimer = setTimeout(() => {
      if (isOrbitalFlying) return;
      const zoom = map.getZoom();
      const c = map.getCenter();
      if (zoom < 13.0) {
        if (guidePill) {
          guidePill.textContent = "Crystal-Clean World Map · Zoom into any neighborhood (13.0+) to inspect live house albedo";
        }
        return;
      }
      if (selectedBuildingId && zoom >= 18.0) return;
      const key = `${c.lat.toFixed(3)}_${c.lng.toFixed(3)}_${Math.round(zoom)}`;
      if (key === lastAnalyzedCenterKey) return;
      lastAnalyzedCenterKey = key;
      const label = pendingExploreLabel || `Area (${c.lat.toFixed(3)}, ${c.lng.toFixed(3)})`;
      pendingExploreLabel = null;
      smartAnalyzeViewport(label);
    }, 150);
  });

  async function flyAndExploreCity(query) {
    const cleanQuery = String(query || "").trim();
    if (!cleanQuery) {
      setStatus("Enter a city, locality or parcel to explore.", true);
      return;
    }
    if (suggestBox) suggestBox.classList.remove("visible");
    setStatus(`Locating "${cleanQuery}" on Earth...`);
    const controller = new AbortController();
    const timeoutId = window.setTimeout(() => controller.abort(), 4000);
    try {
      const c = map.getCenter();
      const resp = await fetch(`/api/v1/explore/geocode?q=${encodeURIComponent(cleanQuery)}&lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`, { signal: controller.signal });
      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.detail || `Could not locate "${cleanQuery}"`);
      }
      const loc = await resp.json();
      const shortName = loc.display_name.split(",").slice(0, 2).join(",");
      pendingExploreLabel = shortName;
      lastAnalyzedCenterKey = "";
      flyGoogleEarth(loc.lon, loc.lat, 16.5);
    } catch (err) {
      const fallback = localSuggestions(cleanQuery)[0];
      if (fallback) {
        setStatus(`Using built-in location for "${cleanQuery}".`);
        pendingExploreLabel = fallback.display_name;
        lastAnalyzedCenterKey = "";
        flyGoogleEarth(fallback.lon, fallback.lat, 16.5);
        return;
      }
      setStatus(`Location lookup failed: ${err.message}`, true);
    } finally {
      clearTimeout(timeoutId);
    }
  }

  // Preset Chip Handlers
  const presetChips = document.querySelectorAll("[data-preset]");
  presetChips.forEach(chip => {
    chip.addEventListener("click", () => {
      syncActive(presetChips, chip);

      const key = chip.getAttribute("data-preset");
      const preset = GLOBAL_PRESETS[key];
      if (!preset) return;

      // Sync meteorological sliders to regional climate preset
      applyClimateParams(preset.tAmb, preset.rhAmb, preset.iSolar, simParams.targetAlbedo);
      pendingExploreLabel = preset.label;
      lastAnalyzedCenterKey = "";
      flyGoogleEarth(preset.center[0], preset.center[1], preset.zoom);
    });
  });

  // Search Bar, Live Google-Maps-Style Autocomplete & Live Weather
  const citySearchInput = document.getElementById("city-search-input");
  const suggestBox = document.getElementById("search-suggestions");
  let suggestTimer = null;
  let suggestItems = [];
  let suggestIndex = -1;
  let suggestRequest = 0;
  let suggestController = null;
  let suggestTimeout = null;

  function localSuggestions(query) {
    const needle = query.toLowerCase();
    const presets = Object.values(GLOBAL_PRESETS)
      .filter((preset) => preset.label.toLowerCase().includes(needle))
      .map((preset) => ({
        display_name: `${preset.label} · preset`,
        lon: preset.center[0],
        lat: preset.center[1],
      }));
    const atlas = (GLOBAL_HEAT_ATLAS.features || [])
      .filter((feature) => String(feature.properties?.name || "").toLowerCase().includes(needle))
      .map((feature) => ({
        display_name: `${feature.properties.name} · heat atlas`,
        lon: feature.geometry.coordinates[0],
        lat: feature.geometry.coordinates[1],
      }));
    return [...presets, ...atlas].slice(0, 6);
  }

  function mergeSuggestions(remote, local) {
    const seen = new Set();
    return [...remote, ...local].filter((item) => {
      const key = String(item.display_name || "").toLowerCase();
      if (!key || seen.has(key)) return false;
      seen.add(key);
      return true;
    }).slice(0, 6);
  }

  function renderSuggestions(items) {
    suggestItems = items || [];
    suggestIndex = -1;
    suggestBox.innerHTML = "";
    if (!suggestItems.length) {
      hideSuggestions();
      return;
    }
    suggestItems.forEach((item, index) => {
      const row = document.createElement("div");
      row.id = `search-suggestion-${index}`;
      row.className = "search-suggest-item";
      row.setAttribute("role", "option");
      row.setAttribute("aria-selected", "false");
      row.textContent = item.display_name;
      row.addEventListener("click", () => chooseSuggestion(index));
      suggestBox.appendChild(row);
    });
    showSuggestions();
  }

  function hideSuggestions() {
    suggestBox.classList.remove("visible");
    citySearchInput.setAttribute("aria-expanded", "false");
    citySearchInput.removeAttribute("aria-activedescendant");
    suggestIndex = -1;
  }

  function showSuggestions() {
    if (!suggestItems.length) return;
    suggestBox.classList.add("visible");
    citySearchInput.setAttribute("aria-expanded", "true");
  }

  function setSuggestIndex(index) {
    if (!suggestItems.length) return;
    suggestIndex = (index + suggestItems.length) % suggestItems.length;
    [...suggestBox.children].forEach((row, i) => row.setAttribute("aria-selected", i === suggestIndex ? "true" : "false"));
    const active = suggestBox.children[suggestIndex];
    if (active) {
      citySearchInput.setAttribute("aria-activedescendant", active.id);
      active.scrollIntoView({ block: "nearest" });
    }
  }

  function chooseSuggestion(index) {
    const item = suggestItems[index];
    if (!item) return;
    citySearchInput.value = item.display_name;
    hideSuggestions();
    syncActive(presetChips, null);
    const shortName = item.display_name.split(",").slice(0, 2).join(",");
    pendingExploreLabel = shortName;
    lastAnalyzedCenterKey = "";
    flyGoogleEarth(item.lon, item.lat, 16.6);
  }

  citySearchInput.addEventListener("input", () => {
    clearTimeout(suggestTimer);
    clearTimeout(suggestTimeout);
    if (suggestController) suggestController.abort();
    suggestRequest += 1;
    const request = suggestRequest;
    const val = citySearchInput.value.trim();
    if (val.length < 2) {
      renderSuggestions([]);
      return;
    }
    const local = localSuggestions(val);
    renderSuggestions(local);
    suggestTimer = setTimeout(async () => {
      const controller = new AbortController();
      suggestController = controller;
      const timeoutId = window.setTimeout(() => controller.abort(), 2500);
      try {
        const c = map.getCenter();
        const resp = await fetch(`/api/v1/explore/suggest?q=${encodeURIComponent(val)}&limit=6&lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`, { signal: controller.signal });
        if (!resp.ok || request !== suggestRequest) return;
        const data = await resp.json();
        if (request === suggestRequest) renderSuggestions(mergeSuggestions(data.suggestions || [], local));
      } catch (_) {
        // Local preset suggestions stay available when the remote index is offline.
      } finally {
        clearTimeout(timeoutId);
        if (suggestController === controller) suggestController = null;
      }
    }, 280);
  });

  document.addEventListener("click", (ev) => {
    if (suggestBox && !ev.target.closest(".search-wrap")) hideSuggestions();
  });

  document.getElementById("btn-city-search").addEventListener("click", () => {
    hideSuggestions();
    syncActive(presetChips, null);
    flyAndExploreCity(citySearchInput.value);
  });
  citySearchInput.addEventListener("keydown", (e) => {
    const suggestionsOpen = suggestBox.classList.contains("visible");
    if (e.key === "ArrowDown" && suggestionsOpen) {
      setSuggestIndex(suggestIndex + 1);
      e.preventDefault();
      return;
    }
    if (e.key === "ArrowUp" && suggestionsOpen) {
      setSuggestIndex(suggestIndex - 1);
      e.preventDefault();
      return;
    }
    if (e.key === "Escape" && suggestionsOpen) {
      hideSuggestions();
      e.preventDefault();
      return;
    }
    if (e.key === "Enter") {
      if (suggestionsOpen && suggestIndex >= 0) {
        chooseSuggestion(suggestIndex);
        e.preventDefault();
        return;
      }
      hideSuggestions();
      syncActive(presetChips, null);
      flyAndExploreCity(citySearchInput.value);
    }
  });

  // Live Open-Meteo Local Weather at Current Home/Viewport Center
  const btnLiveWeather = document.getElementById("btn-live-weather");
  if (btnLiveWeather) {
    btnLiveWeather.addEventListener("click", async () => {
      const c = map.getCenter();
      btnLiveWeather.disabled = true;
      btnLiveWeather.setAttribute("aria-busy", "true");
      btnLiveWeather.textContent = "Fetching...";
      const controller = new AbortController();
      const timeoutId = window.setTimeout(() => controller.abort(), 5000);
      try {
        const resp = await fetch(`/api/v1/explore/weather?lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`, { signal: controller.signal });
        if (!resp.ok) throw new Error(`Weather service returned ${resp.status}`);
        const w = await resp.json();
        applyClimateParams(w.t_amb, w.rh_amb, w.i_solar, simParams.targetAlbedo);
        recalculateCRIMS();
        setStatus(`Live weather synced (${w.t_amb} C, ${w.rh_amb}% RH, ${w.i_solar} W/m2).`);
        scheduleStatusClear(4000);
      } catch (err) {
        setStatus(`Weather sync failed: ${err.message}`, true);
      } finally {
        clearTimeout(timeoutId);
        btnLiveWeather.disabled = false;
        btnLiveWeather.removeAttribute("aria-busy");
        btnLiveWeather.textContent = "Live Weather";
      }
    });
  }

  // Analyze Current Map Viewport Button
  document.getElementById("btn-analyze-viewport").addEventListener("click", () => {
    lastAnalyzedCenterKey = "";
    smartAnalyzeViewport();
  });

  // --- 10. Sliders & Reset ---
  const sliderTamb = document.getElementById("slider-tamb");
  const valTamb = document.getElementById("val-tamb");
  const sliderRhamb = document.getElementById("slider-rhamb");
  const valRhamb = document.getElementById("val-rhamb");
  const sliderIsolar = document.getElementById("slider-isolar");
  const valIsolar = document.getElementById("val-isolar");
  const sliderAlbedo = document.getElementById("slider-target-albedo");
  const valAlbedo = document.getElementById("val-target-albedo");
  const sliderHour = document.getElementById("slider-hour");
  const valHour = document.getElementById("val-hour");
  const btnPlayDay = document.getElementById("btn-play-day");

  function applyClimateParams(tAmb, rhAmb, iSolar, targetAlbedo) {
    simParams.tAmb = tAmb;
    simParams.rhAmb = rhAmb;
    simParams.iSolar = iSolar;
    simParams.targetAlbedo = targetAlbedo;

    sliderTamb.value = tAmb;
    valTamb.textContent = `${tAmb.toFixed(1)} °C`;

    sliderRhamb.value = rhAmb;
    valRhamb.textContent = `${rhAmb} %`;

    sliderIsolar.value = iSolar;
    valIsolar.textContent = `${iSolar} W/m²`;

    sliderAlbedo.value = targetAlbedo;
    valAlbedo.textContent = targetAlbedo.toFixed(2);
  }

  sliderTamb.addEventListener("input", (e) => {
    simParams.tAmb = parseFloat(e.target.value);
    valTamb.textContent = `${simParams.tAmb.toFixed(1)} °C`;
    scheduleRecalculateCRIMS();
  });

  sliderRhamb.addEventListener("input", (e) => {
    simParams.rhAmb = parseFloat(e.target.value);
    valRhamb.textContent = `${simParams.rhAmb} %`;
    scheduleRecalculateCRIMS();
  });

  sliderIsolar.addEventListener("input", (e) => {
    simParams.iSolar = parseFloat(e.target.value);
    valIsolar.textContent = `${simParams.iSolar} W/m²`;
    scheduleRecalculateCRIMS();
  });

  sliderAlbedo.addEventListener("input", (e) => {
    simParams.targetAlbedo = parseFloat(e.target.value);
    valAlbedo.textContent = simParams.targetAlbedo.toFixed(2);
    scheduleRecalculateCRIMS();
  });

  if (sliderHour && valHour) {
    sliderHour.addEventListener("input", (e) => {
      simParams.solarHour = parseFloat(e.target.value);
      valHour.textContent = formatSolarHour(simParams.solarHour);
      updateSolarSunLight(simParams.solarHour);
      scheduleRecalculateCRIMS();
    });
  }

  if (btnPlayDay && sliderHour && valHour) {
    btnPlayDay.addEventListener("click", () => {
      if (dayPlayTimer) {
        clearInterval(dayPlayTimer);
        dayPlayTimer = null;
        btnPlayDay.textContent = "Play Day";
        btnPlayDay.setAttribute("aria-pressed", "false");
        return;
      }
      btnPlayDay.textContent = "Pause";
      btnPlayDay.setAttribute("aria-pressed", "true");
      dayPlayTimer = setInterval(() => {
        let nextH = simParams.solarHour + 0.5;
        if (nextH > 19.0) nextH = 6.0;
        simParams.solarHour = nextH;
        sliderHour.value = nextH;
        valHour.textContent = formatSolarHour(nextH);
        updateSolarSunLight(nextH);
        recalculateCRIMS();
      }, 380);
    });
  }

  // --- 10b. 5cm Custom Drone / Campus Photo Orthophoto Overlay ---
  const btnDroneOverlay = document.getElementById("btn-drone-overlay");
  const droneInput = document.getElementById("drone-file-input");
  if (btnDroneOverlay && droneInput) {
    btnDroneOverlay.addEventListener("click", () => {
      if (droneOverlayActive) {
        if (map.getLayer("drone-ortho-layer")) map.removeLayer("drone-ortho-layer");
        if (map.getSource("drone-ortho-src")) map.removeSource("drone-ortho-src");
        droneOverlayActive = false;
        btnDroneOverlay.textContent = "Overlay 5 cm campus / drone photo";
        btnDroneOverlay.setAttribute("aria-pressed", "false");
        return;
      }
      droneInput.click();
    });

    droneInput.addEventListener("change", (ev) => {
      const file = ev.target.files && ev.target.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = (loadEv) => {
        const b = map.getBounds();
        const coords = [
          [b.getWest(), b.getNorth()],
          [b.getEast(), b.getNorth()],
          [b.getEast(), b.getSouth()],
          [b.getWest(), b.getSouth()]
        ];
        if (map.getLayer("drone-ortho-layer")) map.removeLayer("drone-ortho-layer");
        if (map.getSource("drone-ortho-src")) map.removeSource("drone-ortho-src");
        map.addSource("drone-ortho-src", {
          type: "image",
          url: loadEv.target.result,
          coordinates: coords
        });
        map.addLayer(
          {
            id: "drone-ortho-layer",
            type: "raster",
            source: "drone-ortho-src",
            paint: { "raster-opacity": 0.92, "raster-fade-duration": 0 }
          },
          map.getLayer("bhubaneswar-3d-buildings") ? "bhubaneswar-3d-buildings" : undefined
        );
        droneOverlayActive = true;
        btnDroneOverlay.textContent = "Clear Drone Overlay";
        btnDroneOverlay.setAttribute("aria-pressed", "true");
        setStatus("Anchored 5cm custom aerial/drone imagery onto current viewport.");
        scheduleStatusClear(4500);
      };
      reader.readAsDataURL(file);
      ev.target.value = "";
    });
  }

  document.getElementById("btn-reset").addEventListener("click", () => {
    if (dayPlayTimer) {
      clearInterval(dayPlayTimer);
      dayPlayTimer = null;
      if (btnPlayDay) {
        btnPlayDay.textContent = "Play Day";
        btnPlayDay.setAttribute("aria-pressed", "false");
      }
    }
    simParams.solarHour = 14.0;
    if (sliderHour && valHour) {
      sliderHour.value = 14;
      valHour.textContent = "14:00";
    }
    applyClimateParams(41.5, 55, 920, 0.72);
    updateSolarSunLight(14.0);
    recalculateCRIMS();
  });

  // --- 11. Export GeoJSON & Municipal Work Orders (CSV) ---
  document.getElementById("btn-export").addEventListener("click", () => {
    const dataStr = "data:text/json;charset=utf-8," + encodeURIComponent(JSON.stringify(buildingsGeoJSON, null, 2));
    const downloadAnchor = document.createElement("a");
    downloadAnchor.setAttribute("href", dataStr);
    downloadAnchor.setAttribute("download", "openalbedo_global_simulated.geojson");
    document.body.appendChild(downloadAnchor);
    downloadAnchor.click();
    downloadAnchor.remove();
  });

  // --- 11b. Municipal Heat Inspector Triage Filters ---
  const triageChips = {
    risk: document.getElementById("btn-triage-risk"),
    tin: document.getElementById("btn-triage-tin"),
    concrete: document.getElementById("btn-triage-concrete"),
    green: document.getElementById("btn-triage-green"),
    reset: document.getElementById("btn-triage-reset"),
  };

  function applyTriageFilter(filterType) {
    syncActive(Object.values(triageChips).filter(Boolean), triageChips[filterType] || null);
    if (!map.getLayer("bhubaneswar-3d-buildings")) return;

    if (filterType === "risk") {
      map.setFilter("bhubaneswar-3d-buildings", [">=", ["get", "t_wb_base"], 32.0]);
      setStatus("Filtered view: Showing Dwellings facing Severe Indoor Wet-Bulb Heat Risk (Twb ≥ 32°C).");
    } else if (filterType === "tin") {
      map.setFilter("bhubaneswar-3d-buildings", ["==", ["get", "material"], "Corrugated Industrial Metal"]);
      setStatus("Filtered view: Showing Uninsulated Corrugated Metal / Tin Roofs.");
    } else if (filterType === "concrete") {
      map.setFilter("bhubaneswar-3d-buildings", ["==", ["get", "material"], "Reinforced Concrete Slab"]);
      setStatus("Filtered view: Showing High-Impact Flat Concrete Slabs.");
    } else if (filterType === "green") {
      map.setFilter("bhubaneswar-3d-buildings", ["==", ["get", "material"], "Green / Vegetated Roof"]);
      setStatus("Filtered view: Showing Protected Living Green Roofs.");
    } else {
      map.setFilter("bhubaneswar-3d-buildings", null);
      clearStatus();
    }
  }

  if (triageChips.risk) triageChips.risk.addEventListener("click", () => applyTriageFilter("risk"));
  if (triageChips.tin) triageChips.tin.addEventListener("click", () => applyTriageFilter("tin"));
  if (triageChips.concrete) triageChips.concrete.addEventListener("click", () => applyTriageFilter("concrete"));
  if (triageChips.green) triageChips.green.addEventListener("click", () => applyTriageFilter("green"));
  if (triageChips.reset) triageChips.reset.addEventListener("click", () => applyTriageFilter("reset"));

  // --- Export Municipal Field Work Orders (CSV) ---
  const btnWorkOrders = document.getElementById("btn-export-workorders");
  if (btnWorkOrders) {
    btnWorkOrders.addEventListener("click", () => {
      const features = buildingsGeoJSON.features || [];
      if (features.length === 0) {
        setStatus("No buildings loaded in viewport to export work orders.", true);
        return;
      }

      const rows = [
        [
          "Building_ID",
          "Building_Name",
          "Typology",
          "Substrate_Material",
          "Roof_Area_m2",
          "Current_Albedo",
          "Target_Cool_Albedo",
          "Approved_Intervention",
          "Coating_Litres_Est",
          "Indoor_Temp_Drop_C",
          "WetBulb_Relief_C",
          "Latitude",
          "Longitude",
          "Municipal_Status"
        ]
      ];

      features.forEach(f => {
        const p = f.properties || {};
        const area = Number(p.area_m2) || 100.0;
        const litres = (p.is_canyon_gated || p.material === "Green / Vegetated Roof") ? "0.0" : (area * 0.25).toFixed(1);

        let coords = [0, 0];
        if (f.geometry && f.geometry.coordinates) {
          const ring = f.geometry.type === "Polygon" ? f.geometry.coordinates[0] : f.geometry.coordinates[0][0];
          if (ring && ring.length > 0) {
            coords = ring[0];
          }
        }

        rows.push([
          p.building_id || "",
          `"${(p.name || "").replace(/"/g, '""')}"`,
          p.typology || "",
          `"${(p.material || "").replace(/"/g, '""')}"`,
          area.toFixed(1),
          (Number(p.albedo_base) || 0.22).toFixed(2),
          (Number(p.albedo_cool) || 0.72).toFixed(2),
          `"${(p.recommended_intervention || "").replace(/"/g, '""')}"`,
          litres,
          (Number(p.relief_t_in) || 0.0).toFixed(1),
          (Number(p.relief_t_wb) || 0.0).toFixed(1),
          coords[1].toFixed(5),
          coords[0].toFixed(5),
          `"${(p.action_type || "Evaluation").replace(/"/g, '""')}"`
        ]);
      });

      const csvContent = "data:text/csv;charset=utf-8," + rows.map(r => r.join(",")).join("\n");
      const encodedUri = encodeURI(csvContent);
      const link = document.createElement("a");
      link.setAttribute("href", encodedUri);
      link.setAttribute("download", "openalbedo_municipal_work_orders.csv");
      document.body.appendChild(link);
      link.click();
      link.remove();
      setStatus(`Exported ${features.length} Building Work Orders to openalbedo_municipal_work_orders.csv.`);
      scheduleStatusClear(5000);
    });
  }

  // --- Right Drawer Inspector Actions (Real Building Profile & Work Order Modal) ---
  async function openSelectedBuildingProfile() {
    if (!selectedBuildingId) return;
    const feat = buildingsGeoJSON.features.find(f => f.properties.building_id === selectedBuildingId) || selectedBuildingFeature;
    try {
      // Check if building exists in shared platform index; if external OSM vector, register first
      const probe = await fetch(`/api/v1/buildings/${encodeURIComponent(selectedBuildingId)}`);
      if (probe.ok) {
        window.location.href = `/buildings/${encodeURIComponent(selectedBuildingId)}`;
        return;
      }
      if (feat && feat.geometry) {
        const p = feat.properties || {};
        const ringGeom = feat.geometry.type === "MultiPolygon"
          ? { type: "Polygon", coordinates: feat.geometry.coordinates[0] }
          : feat.geometry;
        const upResp = await fetch("/api/v1/buildings/inspect-point", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            building_id: selectedBuildingId,
            geometry: ringGeom,
            name: p.name || "",
            typology: p.typology || "Building",
            area_m2: Number(p.area_m2) || null,
            height_m: Number(p.height_m) || 6.0,
            street_width_m: Number(p.street_width_m) || 14.0,
            material: p.material || null,
            albedo_surface: Number(p.albedo_base) || null,
          }),
        });
        if (upResp.ok) {
          const up = await upResp.json();
          window.location.href = up.profile_url || `/buildings/${encodeURIComponent(up.building_id)}`;
          return;
        }
        if (upResp.status === 401) {
          setStatus("Sign in at /signin to save and inspect new map parcels.", true);
          return;
        }
      }
      setStatus(`Could not open profile for ${selectedBuildingId}.`, true);
    } catch (err) {
      setStatus(`Failed to open building profile: ${err.message}`, true);
    }
  }

  const btnDrawerProfile = document.getElementById("btn-drawer-profile");
  const btnDrawerWorkOrder = document.getElementById("btn-drawer-workorder");
  const workOrderModal = document.getElementById("workorder-modal");
  const workOrderContent = document.getElementById("wo-content");

  if (btnDrawerProfile) {
    btnDrawerProfile.addEventListener("click", openSelectedBuildingProfile);
  }

  if (btnDrawerWorkOrder && workOrderModal && workOrderContent) {
    btnDrawerWorkOrder.addEventListener("click", () => {
      if (!selectedBuildingId) return;
      const feat = buildingsGeoJSON.features.find(f => f.properties.building_id === selectedBuildingId) || selectedBuildingFeature;
      if (!feat) return;
      const p = feat.properties || {};
      const area = Number(p.area_m2) || 100.0;
      const isPaintBlocked = Boolean(p.is_canyon_gated) || p.material === "Green / Vegetated Roof";
      workOrderContent.textContent =
        `OPENALBEDO FIELD WORK ORDER · ${p.building_id || selectedBuildingId}\n` +
        `----------------------------------------------------------\n` +
        `Parcel Name           : ${p.name || "Unnamed Parcel"}\n` +
        `Substrate Material    : ${p.material || "Unknown"}\n` +
        `Footprint Roof Area   : ${area.toFixed(1)} m²\n` +
        `Sky View Factor (SVF) : ${p.svf != null ? p.svf : "--"}\n` +
        `Recommended Action    : ${p.recommended_intervention || "--"}\n` +
        `Coating Volume Guide  : ${isPaintBlocked ? "N/A (Coating gated — evaluate shade/vegetated roof)" : `${(area * 0.25).toFixed(1)} Litres (@ 0.25 L/m²)`}\n` +
        `Projected Dry-Bulb    : ${p.t_in_base} °C -> ${p.t_in_cool} °C (-${p.relief_t_in} °C)\n` +
        `Projected Wet-Bulb    : ${p.t_wb_base} °C -> ${p.t_wb_cool} °C (-${p.relief_t_wb} °C)\n` +
        `Engineering Rationale : ${p.action_rationale || "--"}`;
      workOrderModal.classList.add("open");
    });

    const woClose = document.getElementById("wo-modal-close");
    if (woClose) woClose.addEventListener("click", () => workOrderModal.classList.remove("open"));
    workOrderModal.addEventListener("click", (e) => {
      if (e.target === workOrderModal) workOrderModal.classList.remove("open");
    });
    const woPrint = document.getElementById("btn-wo-print");
    if (woPrint) woPrint.addEventListener("click", () => window.print());
    const woProf = document.getElementById("btn-wo-profile");
    if (woProf) woProf.addEventListener("click", openSelectedBuildingProfile);

    const woApiOutput = document.getElementById("wo-api-output");
    const woSensorInput = document.getElementById("wo-sensor-tin");
    const btnWoDispatch = document.getElementById("btn-wo-dispatch");
    const btnWoIngest = document.getElementById("btn-wo-ingest");
    const btnWoSimulate = document.getElementById("btn-wo-simulate");
    const btnWoRoi = document.getElementById("btn-wo-roi");
    const btnWoMaterials = document.getElementById("btn-wo-materials");
    const btnWoBatch = document.getElementById("btn-wo-batch");

    function selectedFeature() {
      return buildingsGeoJSON.features.find(f => f.properties.building_id === selectedBuildingId) || selectedBuildingFeature;
    }

    function polygonFor(feature) {
      const geometry = feature && feature.geometry;
      if (!geometry) return null;
      if (geometry.type === "Polygon" && Array.isArray(geometry.coordinates) && geometry.coordinates.length) return geometry;
      if (geometry.type === "MultiPolygon" && geometry.coordinates && geometry.coordinates[0]) {
        return { type: "Polygon", coordinates: geometry.coordinates[0] };
      }
      return null;
    }

    function bounded(value, fallback, min, max) {
      const parsed = Number(value);
      if (!Number.isFinite(parsed)) return fallback;
      return Math.max(min, Math.min(max, parsed));
    }

    function simulationPayloadFor(feature) {
      const geometry = polygonFor(feature);
      if (!feature || !geometry) return null;
      const p = feature.properties || {};
      return {
        building_id: String(p.building_id || selectedBuildingId || "BLD_001"),
        geometry,
        height_m: bounded(p.height_m, 6, 1, 300),
        street_width_m: bounded(p.street_width_m, 14, 1, 100),
        observed_albedo: bounded(p.albedo_base ?? p.albedo ?? p.albedo_surface, 0.18, 0.01, 1),
        t_amb: bounded(simParams.tAmb, 41.5, -40, 65),
        rh_amb: bounded(simParams.rhAmb, 55, 1, 100),
        i_solar: bounded(simParams.iSolar, 920, 100, 1400),
        ach: bounded(p.ach, 3, 0.1, 30),
      };
    }

    function showWorkOrderApiResult(label, data) {
      if (!woApiOutput) return;
      woApiOutput.style.display = "block";
      woApiOutput.textContent = `${label}\n${JSON.stringify(data, null, 2)}`;
    }

    async function callWorkOrderApi(path, body, label, method = "POST", button = null) {
      if (!woApiOutput) return;
      woApiOutput.style.display = "block";
      woApiOutput.textContent = `${label}…`;
      const originalLabel = button ? button.textContent : "";
      if (button) {
        button.disabled = true;
        button.setAttribute("aria-busy", "true");
        button.textContent = "Running…";
      }
      try {
        const options = {
          method,
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" }
        };
        if (method !== "GET") options.body = JSON.stringify(body);
        const response = await fetch(path, options);
        const result = await response.json().catch(() => ({}));
        if (!response.ok) {
          if (response.status === 401) throw new Error("Sign in required (/signin) to perform this action.");
          if (response.status === 403) throw new Error(result.detail || "Municipal role or jurisdiction access required.");
          throw new Error(result.detail || `Request failed (${response.status}).`);
        }
        showWorkOrderApiResult(label, result);
        setStatus(`${label} completed.`);
        scheduleStatusClear(5000);
      } catch (error) {
        showWorkOrderApiResult(`${label} failed`, { detail: error.message });
        setStatus(`${label} failed: ${error.message}`, true);
      } finally {
        if (button && button.isConnected) {
          button.disabled = false;
          button.removeAttribute("aria-busy");
          button.textContent = originalLabel;
        }
      }
    }

    if (btnWoDispatch) {
      btnWoDispatch.addEventListener("click", (event) => {
        const feat = buildingsGeoJSON.features.find(f => f.properties.building_id === selectedBuildingId) || selectedBuildingFeature;
        if (!feat) {
          showWorkOrderApiResult("Municipal work-order dispatch", { detail: "Select a parcel before dispatching a work order." });
          setStatus("Municipal work-order dispatch: select a parcel first.", true);
          return;
        }
        const p = feat.properties || {};
        const area = Math.max(1, Math.min(5_000_000, Number(p.area_m2) || 100));
        const relief = Math.max(0, Math.min(30, Number(p.relief_t_wb) || 0));
        const exceedance = Math.max(0, Math.min(30, Number(p.t_wb_exceedance) ?? Math.max(0, (Number(p.t_wb_base) || 0) - 32)));
        callWorkOrderApi("/api/v1/work-orders/dispatch", {
          building_id: p.building_id || selectedBuildingId,
          roof_area_m2: area,
          recommended_intervention: p.recommended_intervention || "High-Albedo Cool Coating",
          indoor_wet_bulb_relief_c: relief,
          indoor_wet_bulb_exceedance_c: exceedance
        }, "Municipal work-order dispatch", "POST", event.currentTarget);
      });
    }

    if (btnWoIngest) {
      btnWoIngest.addEventListener("click", (event) => {
        const feat = selectedFeature();
        const p = (feat && feat.properties) || {};
        callWorkOrderApi("/api/v1/telemetry/ingest", {
          home_id: p.building_id || selectedBuildingId || "HOME_UNKNOWN",
          typology: p.typology || "INFORMAL_SHEET_METAL",
          t_amb: simParams.tAmb,
          rh_amb: simParams.rhAmb,
          i_solar: simParams.iSolar,
          sensor_t_in_c: Number(woSensorInput ? woSensorInput.value : 38.2),
          sensor_rh_in_pct: simParams.rhAmb,
          albedo: bounded(p.albedo_base ?? p.albedo ?? p.albedo_surface, 0.2, 0.01, 1)
        }, "IoT telemetry ingestion", "POST", event.currentTarget);
      });
    }

    if (btnWoSimulate || btnWoRoi) {
      const runSelectedSimulation = (path, label, button) => {
        const payload = simulationPayloadFor(selectedFeature());
        if (!payload) {
          showWorkOrderApiResult(label, { detail: "Select a parcel with a polygon footprint on the map first." });
          setStatus(`${label}: select a parcel with a polygon footprint first.`, true);
          return;
        }
        callWorkOrderApi(path, payload, label, "POST", button);
      };
      if (btnWoSimulate) {
        btnWoSimulate.addEventListener("click", (event) => runSelectedSimulation("/api/v1/simulate/building", "Engine simulation", event.currentTarget));
      }
      if (btnWoRoi) {
        btnWoRoi.addEventListener("click", (event) => runSelectedSimulation("/api/v1/roi/building", "Cool-roof ROI", event.currentTarget));
      }
    }

    if (btnWoMaterials) {
      btnWoMaterials.addEventListener("click", (event) => {
        callWorkOrderApi("/api/v1/materials", null, "Material priors", "GET", event.currentTarget);
      });
    }

    if (btnWoBatch) {
      btnWoBatch.addEventListener("click", (event) => {
        const features = buildingsGeoJSON.features.filter(polygonFor).slice(0, 10);
        const buildings = features.map(simulationPayloadFor).filter(Boolean);
        if (!buildings.length) {
          showWorkOrderApiResult("Portfolio simulation", { detail: "No polygon footprints are available in the current viewport." });
          setStatus("Portfolio simulation: zoom into a neighborhood with mapped rooftops first.", true);
          return;
        }
        const roofArea = features.reduce((sum, feature) => sum + bounded(feature.properties.area_m2, 100, 1, 5_000_000), 0);
        callWorkOrderApi("/api/v1/simulate/batch", {
          buildings,
          city_area_m2: Math.max(1000, roofArea * 5),
        }, "Portfolio simulation", "POST", event.currentTarget);
      });
    }
  }

  // --- 12. BYO Google Earth Engine Exporter Modal ---
  const geeModal = document.getElementById("gee-modal");
  const geeOutput = document.getElementById("gee-code-output");
  const btnGeeJs = document.getElementById("btn-gee-js");
  const btnGeePy = document.getElementById("btn-gee-py");
  const btnGeeCopy = document.getElementById("btn-gee-copy");
  let geeLang = "javascript";

  async function refreshGeeScript() {
    if (!geeOutput) return;
    const b = map.getBounds();
    const url = `/api/v1/gee/script?min_lon=${b.getWest().toFixed(4)}&min_lat=${b.getSouth().toFixed(4)}&max_lon=${b.getEast().toFixed(4)}&max_lat=${b.getNorth().toFixed(4)}&language=${geeLang}`;
    geeOutput.textContent = "Generating Google Earth Engine script for current map viewport...";
    try {
      const r = await fetch(url);
      const data = await r.json();
      geeOutput.textContent = data.script || "// Failed to generate script";
    } catch (e) {
      geeOutput.textContent = `// Error: ${e.message}`;
    }
  }

  const btnGeeModal = document.getElementById("btn-gee-modal");
  const btnGeeClose = document.getElementById("gee-modal-close");
  if (btnGeeModal && geeModal) {
    btnGeeModal.addEventListener("click", () => {
      geeModal.classList.add("open");
      refreshGeeScript();
    });
  }
  if (btnGeeClose && geeModal) {
    btnGeeClose.addEventListener("click", () => geeModal.classList.remove("open"));
  }
  if (geeModal) {
    geeModal.addEventListener("click", (e) => {
      if (e.target === geeModal) geeModal.classList.remove("open");
    });
  }
  if (btnGeeJs && btnGeePy) {
    btnGeeJs.addEventListener("click", () => {
      geeLang = "javascript";
      syncActive([btnGeeJs, btnGeePy], btnGeeJs);
      refreshGeeScript();
    });
    btnGeePy.addEventListener("click", () => {
      geeLang = "python";
      syncActive([btnGeeJs, btnGeePy], btnGeePy);
      refreshGeeScript();
    });
  }
  if (btnGeeCopy && geeOutput) {
    btnGeeCopy.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(geeOutput.textContent);
        btnGeeCopy.textContent = "Copied!";
        setTimeout(() => { btnGeeCopy.textContent = "Copy Script"; }, 2000);
      } catch {
        btnGeeCopy.textContent = "Select & Ctrl+C";
      }
    });
  }

  // --- 13. Engine A: OpenAlbedo Dynamic Community Store / Locality Mapper ---
  const commModal = document.getElementById("community-modal");
  const btnPinComm = document.getElementById("btn-pin-community");
  const btnCommSave = document.getElementById("btn-comm-save");
  const commStatus = document.getElementById("comm-status");
  let pendingPinCoords = null;

  window._openCommunityModalAt = (lat, lon) => {
    if (!commModal) return;
    pendingPinCoords = { lat, lon };
    const lbl = document.getElementById("comm-coord-label");
    if (lbl) lbl.textContent = `Coordinates: ${lat.toFixed(5)}, ${lon.toFixed(5)}`;
    const nm = document.getElementById("comm-name");
    const nt = document.getElementById("comm-notes");
    if (nm) {
      nm.value = "";
      nm.removeAttribute("aria-invalid");
    }
    if (nt) {
      nt.value = "";
      nt.removeAttribute("aria-invalid");
    }
    if (commStatus) {
      delete commStatus.dataset.tone;
      commStatus.textContent = "";
    }
    commModal.classList.add("open");
    if (nm) nm.focus({ preventScroll: true });
  };

  if (btnPinComm) {
    btnPinComm.addEventListener("click", () => {
      window._openalbedoPinMode = !window._openalbedoPinMode;
      if (window._openalbedoPinMode) {
        map.getCanvas().style.cursor = "crosshair";
        btnPinComm.textContent = "Click Map (Cancel)";
        setStatus("Click anywhere on the map to submit a Community Pin.");
      } else {
        map.getCanvas().style.cursor = "";
        btnPinComm.textContent = "Pin Location";
        clearStatus();
      }
    });
  }

  const commClose = document.getElementById("comm-modal-close");
  if (commClose && commModal) {
    commClose.addEventListener("click", () => commModal.classList.remove("open"));
  }
  if (commModal) {
    commModal.addEventListener("click", (e) => {
      if (e.target === commModal) commModal.classList.remove("open");
    });
  }

  if (btnCommSave && commModal) {
    btnCommSave.addEventListener("click", async () => {
      const nameEl = document.getElementById("comm-name");
      const notesEl = document.getElementById("comm-notes");
      const name = nameEl.value.trim();
      const category = document.getElementById("comm-category").value;
      const notes = notesEl.value.trim();
      const fail = (message, field) => {
        if (commStatus) {
          commStatus.dataset.tone = "error";
          commStatus.textContent = message;
        }
        if (field) {
          field.setAttribute("aria-invalid", "true");
          field.focus();
        }
      };
      nameEl.removeAttribute("aria-invalid");
      notesEl.removeAttribute("aria-invalid");
      if (!name || !pendingPinCoords) {
        fail("Add a place name before saving this pin.", nameEl);
        return;
      }
      if (notes.length < 3) {
        fail("Add a short observation (at least 3 characters).", notesEl);
        return;
      }
      if (commStatus) {
        delete commStatus.dataset.tone;
        commStatus.textContent = "Saving live community pin…";
      }

      btnCommSave.disabled = true;
      btnCommSave.setAttribute("aria-busy", "true");
      btnCommSave.textContent = "Saving...";
      try {
        const resp = await fetch("/api/v1/community/places", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            name,
            category,
            lat: pendingPinCoords.lat,
            lon: pendingPinCoords.lon,
            notes
          })
        });
        if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
        commModal.classList.remove("open");
        if (window._refreshCommunityPlaces) await window._refreshCommunityPlaces();
        if (commStatus) {
          commStatus.dataset.tone = "success";
          commStatus.textContent = `Added "${name}" to the live map.`;
        }
        setStatus(`Added "${name}" (${category}) live to OpenAlbedo Map.`);
        scheduleStatusClear(5000);
      } catch (err) {
        fail(`Failed to save place: ${err.message}`, null);
        setStatus(`Failed to save place: ${err.message}`, true);
      } finally {
        btnCommSave.disabled = false;
        btnCommSave.removeAttribute("aria-busy");
        btnCommSave.textContent = "Save Live to OpenAlbedo Map";
      }
    });
  }

  // Sidebar Panel Collapse / Expand Toggle
  const btnToggleSidebar = document.getElementById("btn-toggle-sidebar");
  const btnExpandSidebar = document.getElementById("btn-expand-sidebar");
  const sidebarPanel = document.getElementById("sidebar-panel");

  function setSidebarCollapsed(collapsed) {
    if (!sidebarPanel) return;
    sidebarPanel.classList.toggle("collapsed", collapsed);
    if (btnToggleSidebar) {
      btnToggleSidebar.textContent = collapsed ? "+" : "-";
      btnToggleSidebar.setAttribute("aria-expanded", String(!collapsed));
      btnToggleSidebar.setAttribute("aria-label", collapsed ? "Expand controls" : "Collapse controls");
    }
    if (btnExpandSidebar) {
      btnExpandSidebar.classList.toggle("visible", collapsed);
      btnExpandSidebar.setAttribute("aria-expanded", String(!collapsed));
    }
  }

  if (btnToggleSidebar && sidebarPanel) {
    btnToggleSidebar.addEventListener("click", () => {
      const nextCollapsed = !sidebarPanel.classList.contains("collapsed");
      setSidebarCollapsed(nextCollapsed);
      if (nextCollapsed && btnExpandSidebar) btnExpandSidebar.focus({ preventScroll: true });
    });
  }
  if (btnExpandSidebar && sidebarPanel) {
    btnExpandSidebar.addEventListener("click", () => {
      setSidebarCollapsed(false);
      sidebarPanel.focus({ preventScroll: true });
    });
  }
  if (window.innerWidth <= 760) {
    setSidebarCollapsed(true);
  }

  // Keyboard-accessible global city destinations
  const kbdLocationList = document.getElementById("keyboard-location-list");
  const kbdLocationStatus = document.getElementById("keyboard-location-status");
  if (kbdLocationList) {
    const quickCities = (GLOBAL_HEAT_ATLAS.features || []).slice(0, 8);
    quickCities.forEach((feat) => {
      const p = feat.properties || {};
      const coords = feat.geometry && feat.geometry.coordinates;
      if (!p.name || !coords) return;
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "preset-chip";
      btn.textContent = p.name;
      btn.addEventListener("click", () => {
        applyClimateParams(Number(p.tAmb), Number(p.rhAmb), Number(p.iSolar), simParams.targetAlbedo);
        pendingExploreLabel = p.name;
        lastAnalyzedCenterKey = "";
        if (kbdLocationStatus) kbdLocationStatus.textContent = `Flying to ${p.name}.`;
        flyGoogleEarth(coords[0], coords[1], 16.0);
      });
      kbdLocationList.appendChild(btn);
    });
  }

  document.querySelectorAll('[data-preset], [data-scenario], [data-mode], [data-basemap], [data-cview], #btn-triage-risk, #btn-triage-tin, #btn-triage-concrete, #btn-triage-green, #btn-triage-reset, #btn-gee-js, #btn-gee-py').forEach(el => {
    el.setAttribute("aria-pressed", el.classList.contains("active") ? "true" : "false");
  });

  // Keep keyboard users inside whichever explorer dialog is open, and return
  // focus to the control that launched it when the dialog closes.
  const explorerModals = [...document.querySelectorAll(".modal-backdrop")];
  const modalFocusables = 'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
  const modalLaunchers = new WeakMap();

  if (explorerModals.length) {
    const observer = new MutationObserver(mutations => {
      mutations.forEach(mutation => {
        if (mutation.attributeName !== "class") return;
        const modal = mutation.target;
        const isOpen = modal.classList.contains("open");
        if (isOpen && !modalLaunchers.has(modal)) {
          const active = document.activeElement;
          if (active && active !== document.body && !modal.contains(active)) {
            modalLaunchers.set(modal, active);
          }
          if (!modal.contains(document.activeElement)) {
            const first = modal.querySelector(modalFocusables);
            if (first) first.focus({ preventScroll: true });
          }
        } else if (!isOpen && modalLaunchers.has(modal)) {
          const launcher = modalLaunchers.get(modal);
          modalLaunchers.delete(modal);
          if (launcher && launcher.isConnected && typeof launcher.focus === "function") {
            launcher.focus();
          }
        }
      });
    });
    explorerModals.forEach(modal => observer.observe(modal, { attributes: true, attributeFilter: ["class"] }));

    document.addEventListener("keydown", event => {
      const modal = explorerModals.find(item => item.classList.contains("open"));
      if (!modal) return;
      if (event.key === "Escape") {
        modal.classList.remove("open");
        event.preventDefault();
        return;
      }
      if (event.key !== "Tab") return;
      const focusable = [...modal.querySelectorAll(modalFocusables)].filter(el => el.offsetParent !== null);
      if (!focusable.length) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        last.focus();
        event.preventDefault();
      } else if (!event.shiftKey && document.activeElement === last) {
        first.focus();
        event.preventDefault();
      }
    });
  }

  // --- Scale Hardware & Viewport Grid Peak-Shaving ---
  const expHwEl = document.getElementById("exp-hw-backend");
  if (expHwEl) {
    fetch("/api/v1/scale/hardware")
      .then(r => (r.ok ? r.json() : null))
      .then(hw => {
        if (!hw) { expHwEl.textContent = "CPU"; return; }
        expHwEl.textContent = hw.cuda_available
          ? `CUDA (${hw.device_name || "GPU"})`
          : hw.active_backend === "numba_cpu_parallel"
            ? "Numba Parallel"
            : String(hw.active_backend || "NumPy");
      })
      .catch(() => { expHwEl.textContent = "Offline"; });
  }

  const btnGridShaving = document.getElementById("btn-grid-shaving");
  if (btnGridShaving) {
    btnGridShaving.addEventListener("click", async () => {
      const feats = (buildingsGeoJSON && buildingsGeoJSON.features) || [];
      let totalEffArea = 0;
      feats.forEach(f => {
        const p = f.properties || {};
        const area = Number(p.area_m2) || 120;
        const alb = Number(p.albedo_base) || 0.22;
        const delta = Math.max(0, (simParams.targetAlbedo || 0.72) - alb);
        if (!p.is_paint_blocked) totalEffArea += area * delta;
      });
      if (totalEffArea <= 0) totalEffArea = 10000;
      btnGridShaving.disabled = true;
      try {
        const r = await fetch("/api/v1/scale/grid-peak-shaving", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            total_effective_cool_area_m2: totalEffArea,
            peak_solar_irradiance_w_m2: simParams.iSolar || 920,
            ac_penetration_rate: 0.45,
            ac_cop: 2.8,
            feeder_capacity_mw: 50.0,
          }),
        });
        if (!r.ok) throw new Error(`HTTP ${r.status}`);
        const g = await r.json();
        const mweEl = document.getElementById("exp-grid-mwe");
        const usdEl = document.getElementById("exp-grid-usd");
        if (mweEl) mweEl.textContent = `${Number(g.avoided_ac_electrical_load_mw).toFixed(2)} MWe`;
        if (usdEl) usdEl.textContent = `$${Number(g.daily_peak_grid_value_usd).toLocaleString()}/day`;
        setStatus(`Viewport Grid Relief: ${g.avoided_ac_electrical_load_mw} MWe avoided (${g.transformer_headroom_gain_pct}% feeder headroom).`);
        scheduleStatusClear(5000);
      } catch (err) {
        setStatus(`Grid calculation failed: ${err.message}`, true);
      } finally {
        btnGridShaving.disabled = false;
      }
    });
  }
});
