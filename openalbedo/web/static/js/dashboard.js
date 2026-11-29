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

  if (window.pmtiles && typeof maplibregl.addProtocol === "function") {
    const pmtilesProtocol = new pmtiles.Protocol();
    maplibregl.addProtocol("pmtiles", pmtilesProtocol.tile);
  }

  const map = new maplibregl.Map({
    container: "map",
    style: "https://tiles.openfreemap.org/styles/liberty",
    center: GLOBAL_PRESETS.bhubaneswar.center,
    zoom: 12.8,
    pitch: 0,
    bearing: 0,
    antialias: true,
    fadeDuration: 0,
    maxTileCacheSize: 1000,
    refreshExpiredTiles: false
  });

  // Google-Earth-style 3D spherical globe + glowing space horizon (MapLibre GL v5+)
  map.on("style.load", () => {
    if (typeof map.setProjection === "function") {
      map.setProjection({ type: "globe" });
    }
    if (typeof map.setSky === "function") {
      map.setSky({
        "sky-color": "#020612",
        "horizon-color": "#1d4ed8",
        "fog-color": "#09152b",
        "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 1, 5, 1, 7, 0]
      });
    }
  });

  let orbitalFlightSeq = 0;
  let isOrbitalFlying = false;

  function flyGoogleEarth(lon, lat, targetZoom = 16.4) {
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
        pitch: 10,
        bearing: -15,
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

  // --- 2. Color Expressions for MapLibre (Continuous Multi-Spectral Thermal Scale) ---
  const colorExpressions = {
    albedo: [
      "interpolate",
      ["linear"],
      ["get", "albedo_base"],
      0.08, "#d90429",
      0.14, "#ea580c",
      0.18, "#f97316",
      0.22, "#f59e0b",
      0.26, "#84cc16",
      0.30, "#10b981",
      0.36, "#06b6d4",
      0.45, "#0284c7",
      0.58, "#38bdf8",
      0.72, "#ffffff"
    ],
    material: [
      "match",
      ["get", "material"],
      "Corrugated Industrial Metal", "#f43f5e",
      "Reinforced Concrete Slab", "#38bdf8",
      "Clay / Terracotta Tile", "#f59e0b",
      "Green / Vegetated Roof", "#10b981",
      "High-Albedo / Cool Membrane", "#a855f7",
      "#94a3b8"
    ],
    wetbulb: [
      "interpolate",
      ["linear"],
      ["get", "t_wb_base"],
      26.0, "#10b981",
      30.0, "#eab308",
      32.5, "#f97316",
      34.5, "#ef4444"
    ],
    policy: [
      "case",
      ["==", ["get", "is_canyon_gated"], true], "#e11d48",
      ["==", ["get", "material"], "Green / Vegetated Roof"], "#10b981",
      ["==", ["get", "material"], "High-Albedo / Cool Membrane"], "#a855f7",
      ["==", ["get", "material"], "Corrugated Industrial Metal"], "#06b6d4",
      "#38bdf8"
    ]
  };

  // --- 3. Legend Configurations (Continuous Multi-Spectral Thermal Scale) ---
  const legendConfigs = {
    albedo: {
      title: "Rooftop albedo (α)",
      gradient: "linear-gradient(to right, #d90429, #ea580c, #f97316, #f59e0b, #84cc16, #10b981, #06b6d4, #0284c7, #38bdf8, #ffffff)",
      labels: ["0.08", ".18", ".26", ".36", ".45", ".58", ".72+"]
    },
    material: {
      title: "Substrate CNN Classifier",
      gradient: "linear-gradient(to right, #f43f5e 20%, #38bdf8 20% 40%, #f59e0b 40% 60%, #10b981 60% 80%, #a855f7 80%)",
      labels: ["Metal", "Concrete", "Clay", "Green", "Membrane"]
    },
    wetbulb: {
      title: "Indoor Wet-Bulb Stress (Twb)",
      gradient: "linear-gradient(to right, #10b981, #eab308, #f97316, #ef4444)",
      labels: ["< 28 °C (Safe)", "30 °C", "32.5 °C", "> 34.5 °C (Lethal)"]
    },
    policy: {
      title: "Municipal Intervention",
      gradient: "linear-gradient(to right, #38bdf8 25%, #06b6d4 25% 50%, #10b981 50% 75%, #e11d48 75%)",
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
  function setStatus(message, isError = false, isScanning = false) {
    statusEl.textContent = message;
    if (isError) {
      statusEl.className = "status-banner visible error";
    } else if (isScanning) {
      statusEl.className = "status-banner visible scanning";
    } else {
      statusEl.className = "status-banner visible";
    }
  }
  function clearStatus() {
    statusEl.className = "status-banner";
  }

  // --- 5. Map Load & Layer Setup (Crisp Google-Earth 3D Globe Stack) ---
  let libertyGeometryLayers = [];

  function applyBasemapMode(mode) {
    activeBasemap = mode;
    const isSat = mode === "satellite";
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
    if (map.getLayer("osm-raster-floor")) map.setLayoutProperty("osm-raster-floor", "visibility", visMap);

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
        "circle-color": ["interpolate", ["linear"], ["get", "tAmb"], 30, "#f59e0b", 38, "#f97316", 44, "#ef4444"],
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
        "circle-color": ["interpolate", ["linear"], ["get", "albedo"], 0.19, "#ef4444", 0.23, "#f97316", 0.27, "#38bdf8"],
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
        "text-field": ["concat", ["get", "name"], "\nα ", ["to-string", ["get", "albedo"]], " · -", ["to-string", ["get", "relief"]], "°C"],
        "text-size": ["interpolate", ["linear"], ["zoom"], 2, 10, 8, 12],
        "text-offset": [0, 1.5],
        "text-anchor": "top",
        "text-allow-overlap": false
      },
      paint: {
        "text-color": "#f8fafc",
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
      minzoom: 14.5,
      paint: {
        "fill-extrusion-color": colorExpressions[currentMode],
        "fill-extrusion-height": ["+", ["get", "height_m"], 0.6],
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
        "line-color": "#0f172a",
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
        "fill-extrusion-color": "#38bdf8",
        "fill-extrusion-height": ["+", ["get", "height_m"], 2.4],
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
        "line-color": "#38bdf8",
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
      selectBuilding(feat.properties, true, [e.lngLat.lng, e.lngLat.lat]);
    });

    let activeMapPopup = null;

    // Click ANY terrain/map location — Open Location Inspector Popup or select underlying real building
    map.on("click", (e) => {
      if (window._openalbedoPinMode) {
        window._openalbedoPinMode = false;
        map.getCanvas().style.cursor = "";
        const pinBtn = document.getElementById("btn-pin-community");
        if (pinBtn) pinBtn.textContent = "+ Pin New Store / Locality";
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
        "circle-color": "#10b981",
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
  });

  // --- 6. Building Inspector Drawer & Live Satellite Calibration ---
  const drawer = document.getElementById("inspector-drawer");
  const satPreviewBox = document.getElementById("drawer-sat-preview");
  const btnCalibrateLive = document.getElementById("btn-calibrate-live");

  document.getElementById("drawer-close").addEventListener("click", () => {
    drawer.classList.remove("open");
    selectedBuildingId = null;
    if (map.getLayer("bhubaneswar-highlight")) {
      map.setFilter("bhubaneswar-highlight", ["==", ["get", "building_id"], ""]);
    }
    if (map.getLayer("bhubaneswar-highlight-border")) {
      map.setFilter("bhubaneswar-highlight-border", ["==", ["get", "building_id"], ""]);
    }
  });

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
    const sunColor = isLowSun ? "#fbbf24" : "#ffffff";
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
      slabEl.setAttribute("fill", isCool ? "#f8fafc" : "#475569");
      slabLbl.setAttribute("fill", isCool ? "#0f172a" : "#f8fafc");
      slabLbl.textContent = `α = ${Number(activeAlb).toFixed(2)} ${isCool ? "COOL COATED ROOF" : "BASELINE ROOF"}`;
    }

    const fluxEl = document.getElementById("cutaway-heat-flux");
    if (fluxEl) {
      fluxEl.setAttribute("opacity", isCool ? "0.22" : "0.95");
      fluxEl.setAttribute("stroke", isCool ? "#38bdf8" : "#f87171");
    }

    const gTop = document.getElementById("grad-top");
    const gBot = document.getElementById("grad-bot");
    if (gTop && gBot) {
      if (activeTin >= 45.0) {
        gTop.setAttribute("stop-color", "#ef4444"); gTop.setAttribute("stop-opacity", "0.62");
        gBot.setAttribute("stop-color", "#f97316"); gBot.setAttribute("stop-opacity", "0.20");
      } else if (activeTin >= 36.0) {
        gTop.setAttribute("stop-color", "#f59e0b"); gTop.setAttribute("stop-opacity", "0.45");
        gBot.setAttribute("stop-color", "#fbbf24"); gBot.setAttribute("stop-opacity", "0.14");
      } else {
        gTop.setAttribute("stop-color", "#10b981"); gTop.setAttribute("stop-opacity", "0.45");
        gBot.setAttribute("stop-color", "#38bdf8"); gBot.setAttribute("stop-opacity", "0.16");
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
      document.querySelectorAll(".cutaway-tab").forEach(t => t.classList.remove("active"));
      tab.classList.add("active");
      cutawayViewMode = tab.getAttribute("data-cview") || "base";
      renderThermalCutaway(lastSelectedProps);
    });
  });

  function selectBuilding(props, resetSatPreview = false, centroidCoords = null) {
    selectedBuildingId = props.building_id;
    if (map.getLayer("bhubaneswar-highlight")) {
      map.setFilter("bhubaneswar-highlight", ["==", ["get", "building_id"], props.building_id]);
    }
    if (map.getLayer("bhubaneswar-highlight-border")) {
      map.setFilter("bhubaneswar-highlight-border", ["==", ["get", "building_id"], props.building_id]);
    }
    if (centroidCoords && Array.isArray(centroidCoords) && centroidCoords.length === 2) {
      map.easeTo({
        center: centroidCoords,
        zoom: Math.max(map.getZoom(), 18.8),
        pitch: 64,
        bearing: -24,
        duration: 950,
        essential: true
      });
    }

    if (resetSatPreview) {
      satPreviewBox.classList.remove("visible");
      btnCalibrateLive.disabled = false;
      btnCalibrateLive.textContent = "Calibrate Live from Space (ESRI 30cm + Sentinel-2)";
      cutawayViewMode = "base";
      document.querySelectorAll(".cutaway-tab").forEach(t => t.classList.remove("active"));
      const bTab = document.getElementById("btn-cutaway-base");
      if (bTab) bTab.classList.add("active");
      if (centroidCoords) {
        loadStreetContextPhoto(centroidCoords[1], centroidCoords[0]);
      }
    }

    document.getElementById("drawer-building-tag").textContent = props.building_id;
    document.getElementById("drawer-building-name").textContent = props.name;
    document.getElementById("drawer-typology").textContent = props.typology;
    document.getElementById("drawer-material").textContent = props.material;

    document.getElementById("drawer-t-in-base").textContent = `${props.t_in_base} °C`;
    document.getElementById("drawer-t-in-cool").textContent = `${props.t_in_cool} °C (-${props.relief_t_in} °C)`;
    document.getElementById("drawer-t-wb-base").textContent = `${props.t_wb_base} °C`;
    document.getElementById("drawer-t-wb-cool").textContent = `${props.t_wb_cool} °C (-${props.relief_t_wb} °C)`;
    document.getElementById("drawer-svf").textContent = props.svf;
    document.getElementById("drawer-u-val").textContent = `${props.u_mat} W/m²K`;

    document.getElementById("drawer-action-type").textContent = props.action_type;
    document.getElementById("drawer-coating").textContent = props.recommended_intervention;
    document.getElementById("drawer-rationale").textContent = props.action_rationale;

    // 3-Tiered Actionable Intervention Calculation (Budget / Medium / Premium)
    const areaM2 = Number(props.area_m2) || 50.0;
    const tInBase = Number(props.t_in_base) || 57.8;

    const t1Cost = Math.max(15, Math.round(areaM2 * 1.20));
    const t1Relief = 8.5;
    const t1Temp = Math.max(28.0, tInBase - t1Relief).toFixed(1);
    const t1CostEl = document.getElementById("tier-1-cost");
    const t1ReliefEl = document.getElementById("tier-1-relief");
    if (t1CostEl) t1CostEl.textContent = `$${t1Cost} Total ($1.20/m²)`;
    if (t1ReliefEl) t1ReliefEl.textContent = `Indoor Temp Drops to ${t1Temp} °C (-${t1Relief} °C)`;

    const t2Cost = Math.max(45, Math.round(areaM2 * 3.50));
    const t2Relief = 11.8;
    const t2Temp = Math.max(26.0, tInBase - t2Relief).toFixed(1);
    const t2CostEl = document.getElementById("tier-2-cost");
    const t2ReliefEl = document.getElementById("tier-2-relief");
    if (t2CostEl) t2CostEl.textContent = `$${t2Cost} Total ($3.50/m²)`;
    if (t2ReliefEl) t2ReliefEl.textContent = `Indoor Temp Drops to ${t2Temp} °C (-${t2Relief} °C)`;

    const t3Cost = Math.max(150, Math.round(areaM2 * 12.00));
    const t3Relief = 14.6;
    const t3Temp = Math.max(24.0, tInBase - t3Relief).toFixed(1);
    const t3CostEl = document.getElementById("tier-3-cost");
    const t3ReliefEl = document.getElementById("tier-3-relief");
    if (t3CostEl) t3CostEl.textContent = `$${t3Cost} Total ($12.00/m²)`;
    if (t3ReliefEl) t3ReliefEl.textContent = `Indoor Temp Drops to ${t3Temp} °C (-${t3Relief} °C) + Energy`;

    renderThermalCutaway(props);
    drawer.classList.add("open");
  }

  async function runLiveCalibration(featOverride = null) {
    const targetId = featOverride ? featOverride.properties.building_id : selectedBuildingId;
    if (!targetId) return;
    const feat = featOverride || buildingsGeoJSON.features.find(f => f.properties.building_id === targetId);
    if (!feat || !feat.geometry) return;

    btnCalibrateLive.disabled = true;
    btnCalibrateLive.textContent = "Fetching 30cm ESRI + Live Sentinel-2...";

    try {
      const resp = await fetch("/api/v1/calibrate/building", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          building_id: feat.properties.building_id,
          geometry: feat.geometry,
          height_m: feat.properties.height_m || 6.0,
          street_width_m: feat.properties.street_width_m || 12.0,
          override_material: null,
          t_amb: simParams.tAmb,
          rh_amb: simParams.rhAmb,
          i_solar: simParams.iSolar
        })
      });

      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.detail || `HTTP ${resp.status}`);
      }

      const cal = await resp.json();
      const sim = cal.simulation;

      // Update building properties in memory & map using live CNN + SH-CC + CRIMS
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
      document.getElementById("drawer-sat-img").src = `data:image/png;base64,${cal.patch_png_base64}`;
      document.getElementById("drawer-sat-mode").textContent = cal.sentinel2_available ? "S2 L2A + ESRI 30cm" : "ESRI 30cm Linear";
      document.getElementById("drawer-sat-albedo").textContent = cal.calibrated_albedo.toFixed(3);
      document.getElementById("drawer-sat-lum").textContent = cal.uncalibrated_rgb_luminance.toFixed(3);
      document.getElementById("drawer-sat-shadow").textContent = `${(cal.shadow_fraction * 100).toFixed(1)}%`;
      document.getElementById("drawer-sat-s2").textContent = cal.sentinel2_care_albedo !== null ? cal.sentinel2_care_albedo.toFixed(3) : "Offline/Fallback";
      const cnnConf = (sim.material_confidence * 100).toFixed(1);
      document.getElementById("drawer-sat-note").textContent = `CNN: ${sim.material} (${cnnConf}%). ${cal.diagnostic_note}`;

      satPreviewBox.classList.add("visible");
      selectBuilding(feat.properties, false);
      refreshCityMetrics();
    } catch (err) {
      document.getElementById("drawer-sat-note").textContent = `Calibration error: ${err.message}`;
      satPreviewBox.classList.add("visible");
    } finally {
      btnCalibrateLive.disabled = false;
      btnCalibrateLive.textContent = "Re-Calibrate Live from Space";
    }
  }

  btnCalibrateLive.addEventListener("click", () => runLiveCalibration());

  // --- 6b. Basemap Switcher (Street 3D Map vs Crisp Google-Earth Satellite Hybrid) ---
  const basemapButtons = document.querySelectorAll(".basemap-btn");
  basemapButtons.forEach(btn => {
    btn.addEventListener("click", () => {
      basemapButtons.forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
      applyBasemapMode(btn.getAttribute("data-basemap"));
    });
  });

  // --- 7. Mode & Scenario Filtering ---
  const modeButtons = document.querySelectorAll(".mode-btn[data-mode]");
  modeButtons.forEach(btn => {
    btn.addEventListener("click", () => {
      modeButtons.forEach(b => b.classList.remove("active"));
      btn.classList.add("active");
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
      scenarioCards.forEach(c => c.classList.remove("active"));
      card.classList.add("active");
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
    return term1 + term2 + term3 + term4 + term5;
  }

  function recalculateCRIMS() {
    const tAmb = simParams.tAmb;
    const rhAmb = simParams.rhAmb;
    const hourNorm = Math.max(0.0, Math.min(1.0, (simParams.solarHour - 5.5) / 13.5));
    const diurnalScale = Math.max(0.10, Math.sin(Math.PI * hourNorm) / 0.917);
    const iSolar = simParams.iSolar * diurnalScale;

    buildingsGeoJSON.features.forEach(f => {
      const p = f.properties;
      const cosTheta = p.cos_theta_z || 0.94;
      const uMat = p.u_mat;
      const svf = p.svf;
      const hEffExt = 10.5 + svf * 5.2;
      const uAssembly = 1.0 / (1.0 / hEffExt + 1.0 / uMat + 1.0 / 8.29);

      const heightClamped = Math.min(3.5, p.height_m);
      const gVent = 0.33 * 3.0 * heightClamped;
      const gEnv = 2.4 * (4.0 * Math.sqrt(p.area_m2) * heightClamped) / Math.max(1.0, p.area_m2) + 1.2;
      const gLoss = gEnv + gVent;
      const piMs = uAssembly / (uAssembly + gLoss);

      // Baseline
      const qAbsBase = (1.0 - p.albedo_base) * iSolar * cosTheta;
      const deltaTInBase = piMs * (qAbsBase / hEffExt);
      const tInBase = tAmb + deltaTInBase;

      const eSatAmb = ardenBuckSatVapor(tAmb);
      const eSatInBase = ardenBuckSatVapor(tInBase);
      const rhInBase = Math.max(1.0, Math.min(100.0, rhAmb * (eSatAmb / eSatInBase)));
      const tWbBase = stullWetBulb(tInBase, rhInBase);

      // Cooled (protect living green roofs, pre-cooled membranes, and deep canyon traps)
      let albCool = simParams.targetAlbedo;
      if (
        p.is_canyon_gated ||
        p.material === "High-Albedo / Cool Membrane" ||
        p.material === "Green / Vegetated Roof"
      ) {
        albCool = p.albedo_base;
      }

      const qAbsCool = (1.0 - albCool) * iSolar * cosTheta;
      const deltaTInCool = piMs * (qAbsCool / hEffExt);
      const tInCool = tAmb + deltaTInCool;

      const eSatInCool = ardenBuckSatVapor(tInCool);
      const rhInCool = Math.max(1.0, Math.min(100.0, rhAmb * (eSatAmb / eSatInCool)));
      const tWbCool = stullWetBulb(tInCool, rhInCool);

      p.t_in_base = parseFloat(tInBase.toFixed(1));
      p.t_in_cool = parseFloat(tInCool.toFixed(1));
      p.t_wb_base = parseFloat(tWbBase.toFixed(1));
      p.t_wb_cool = parseFloat(tWbCool.toFixed(1));
      p.relief_t_in = parseFloat((tInBase - tInCool).toFixed(1));
      p.relief_t_wb = parseFloat((tWbBase - tWbCool).toFixed(1));
      p.exceedance_base = tWbBase > 32.0;
      p.exceedance_cool = tWbCool > 32.0;

      if (selectedBuildingId === p.building_id) {
        selectBuilding(p);
      }
    });

    if (map.getSource("bhubaneswar-data")) {
      map.getSource("bhubaneswar-data").setData(buildingsGeoJSON);
    }

    refreshCityMetrics();
  }

  function refreshCityMetrics() {
    const allFeatures = buildingsGeoJSON.features;
    const scen1Count = allFeatures.filter(f => f.properties.scenario === 1).length;
    const scen2Count = allFeatures.filter(f => f.properties.scenario === 2).length;
    const scen3Count = allFeatures.filter(f => f.properties.scenario === 3).length;

    document.getElementById("count-scen-all").textContent = `${allFeatures.length} Buildings`;
    document.getElementById("count-scen-1").textContent = `${scen1Count} Parcels`;
    document.getElementById("count-scen-2").textContent = `${scen2Count} Parcels`;
    document.getElementById("count-scen-3").textContent = `${scen3Count} Parcels`;

    let visibleFeatures = allFeatures;
    if (currentScenario !== "all") {
      const scenNum = parseInt(currentScenario, 10);
      visibleFeatures = allFeatures.filter(f => f.properties.scenario === scenNum);
    }

    if (visibleFeatures.length === 0) {
      document.getElementById("metric-buildings-count").textContent = "0 Buildings";
      return;
    }

    let sumAlbedo = 0;
    let sumRelief = 0;
    visibleFeatures.forEach(f => {
      sumAlbedo += f.properties.albedo_base;
      sumRelief += f.properties.relief_t_in;
    });

    document.getElementById("metric-buildings-count").textContent = `${visibleFeatures.length} Buildings`;
    document.getElementById("metric-mean-albedo").textContent = (sumAlbedo / visibleFeatures.length).toFixed(2);
    document.getElementById("metric-solar").textContent = `${simParams.iSolar} W/m²`;
    document.getElementById("metric-relief").textContent = `-${(sumRelief / visibleFeatures.length).toFixed(1)} °C`;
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
    drawer.classList.remove("open");

    if (map.getSource("bhubaneswar-data")) {
      map.getSource("bhubaneswar-data").setData(buildingsGeoJSON);
    }
    if (map.getLayer("bhubaneswar-highlight")) {
      map.setFilter("bhubaneswar-highlight", ["==", ["get", "building_id"], ""]);
    }

    currentScenario = "all";
    scenarioCards.forEach(c => c.classList.remove("active"));
    document.getElementById("card-scen-all").classList.add("active");
    if (map.getLayer("bhubaneswar-3d-buildings")) {
      map.setFilter("bhubaneswar-3d-buildings", null);
    }

    document.getElementById("active-city-badge").textContent = `Global Engine · ${cityLabel}`;
    refreshCityMetrics();
  }

  async function loadViewportBuildings(bbox, cityLabel, source = "overture") {
    if (exploreInFlight) return;
    exploreInFlight = true;
    setStatus(`📡 Calibrating Space Pixels (ESRI 30cm + Sentinel-2) for ${cityLabel}...`, false, true);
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
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.detail || `HTTP ${resp.status}`);
      }

      const geojson = await resp.json();
      applyEvaluatedGeoJSON(geojson, cityLabel);
      const s2Info = (geojson.meta && geojson.meta.sentinel2_live && geojson.meta.sentinel2_date)
        ? ` · Live S2 ${geojson.meta.sentinel2_date.slice(0, 10)}`
        : "";
      setStatus(`Loaded ${geojson.features.length} buildings in ${cityLabel}${s2Info}.`);
      setTimeout(clearStatus, 4500);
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
    setStatus(`📡 Calibrating ${dedup.size} Parcels from Space for ${cityLabel}...`, false, true);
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
      setTimeout(clearStatus, 4500);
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
      if (guidePill) {
        guidePill.textContent = "Crystal-Clean World Map · Zoom into any neighborhood (14.5+) to inspect live house albedo";
      }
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
      if (zoom < 14.5) {
        if (guidePill) {
          guidePill.textContent = "Crystal-Clean World Map · Zoom into any neighborhood (14.5+) to inspect live house albedo";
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
    }, 650);
  });

  async function flyAndExploreCity(query) {
    if (!query || !query.trim()) return;
    if (suggestBox) suggestBox.classList.remove("visible");
    setStatus(`Locating "${query}" on Earth...`);
    try {
      const c = map.getCenter();
      const resp = await fetch(`/api/v1/explore/geocode?q=${encodeURIComponent(query.trim())}&lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`);
      if (!resp.ok) {
        const errData = await resp.json().catch(() => ({}));
        throw new Error(errData.detail || `Could not locate "${query}"`);
      }
      const loc = await resp.json();
      const shortName = loc.display_name.split(",").slice(0, 2).join(",");
      pendingExploreLabel = shortName;
      lastAnalyzedCenterKey = "";
      flyGoogleEarth(loc.lon, loc.lat, 16.5);
    } catch (err) {
      setStatus(`Location lookup failed: ${err.message}`, true);
    }
  }

  // Preset Chip Handlers
  const presetChips = document.querySelectorAll(".preset-chip");
  presetChips.forEach(chip => {
    chip.addEventListener("click", () => {
      presetChips.forEach(c => c.classList.remove("active"));
      chip.classList.add("active");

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

  citySearchInput.addEventListener("input", () => {
    clearTimeout(suggestTimer);
    const val = citySearchInput.value.trim();
    if (val.length < 2) {
      suggestBox.classList.remove("visible");
      suggestBox.innerHTML = "";
      return;
    }
    suggestTimer = setTimeout(async () => {
      try {
        const c = map.getCenter();
        const resp = await fetch(`/api/v1/explore/suggest?q=${encodeURIComponent(val)}&limit=6&lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`);
        if (!resp.ok) return;
        const data = await resp.json();
        const items = data.suggestions || [];
        if (items.length === 0) {
          suggestBox.classList.remove("visible");
          return;
        }
        suggestBox.innerHTML = "";
        items.forEach(item => {
          const row = document.createElement("div");
          row.className = "search-suggest-item";
          row.textContent = item.display_name;
          row.addEventListener("click", () => {
            citySearchInput.value = item.display_name;
            suggestBox.classList.remove("visible");
            presetChips.forEach(c => c.classList.remove("active"));
            const shortName = item.display_name.split(",").slice(0, 2).join(",");
            pendingExploreLabel = shortName;
            lastAnalyzedCenterKey = "";
            flyGoogleEarth(item.lon, item.lat, 16.6);
          });
          suggestBox.appendChild(row);
        });
        suggestBox.classList.add("visible");
      } catch (_) { }
    }, 280);
  });

  document.addEventListener("click", (ev) => {
    if (suggestBox && !ev.target.closest(".search-wrap")) {
      suggestBox.classList.remove("visible");
    }
  });

  document.getElementById("btn-city-search").addEventListener("click", () => {
    presetChips.forEach(c => c.classList.remove("active"));
    flyAndExploreCity(citySearchInput.value);
  });
  citySearchInput.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      presetChips.forEach(c => c.classList.remove("active"));
      flyAndExploreCity(citySearchInput.value);
    }
  });

  // Live Open-Meteo Local Weather at Current Home/Viewport Center
  const btnLiveWeather = document.getElementById("btn-live-weather");
  if (btnLiveWeather) {
    btnLiveWeather.addEventListener("click", async () => {
      const c = map.getCenter();
      btnLiveWeather.disabled = true;
      btnLiveWeather.textContent = "Fetching...";
      try {
        const resp = await fetch(`/api/v1/explore/weather?lat=${c.lat.toFixed(4)}&lon=${c.lng.toFixed(4)}`);
        const w = await resp.json();
        applyClimateParams(w.t_amb, w.rh_amb, w.i_solar, simParams.targetAlbedo);
        recalculateCRIMS();
        setStatus(`Live weather synced (${w.t_amb} C, ${w.rh_amb}% RH, ${w.i_solar} W/m2).`);
        setTimeout(clearStatus, 4000);
      } catch (err) {
        setStatus(`Weather sync failed: ${err.message}`, true);
      } finally {
        btnLiveWeather.disabled = false;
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
    recalculateCRIMS();
  });

  sliderRhamb.addEventListener("input", (e) => {
    simParams.rhAmb = parseFloat(e.target.value);
    valRhamb.textContent = `${simParams.rhAmb} %`;
    recalculateCRIMS();
  });

  sliderIsolar.addEventListener("input", (e) => {
    simParams.iSolar = parseFloat(e.target.value);
    valIsolar.textContent = `${simParams.iSolar} W/m²`;
    recalculateCRIMS();
  });

  sliderAlbedo.addEventListener("input", (e) => {
    simParams.targetAlbedo = parseFloat(e.target.value);
    valAlbedo.textContent = simParams.targetAlbedo.toFixed(2);
    recalculateCRIMS();
  });

  if (sliderHour && valHour) {
    sliderHour.addEventListener("input", (e) => {
      simParams.solarHour = parseFloat(e.target.value);
      valHour.textContent = formatSolarHour(simParams.solarHour);
      updateSolarSunLight(simParams.solarHour);
      recalculateCRIMS();
    });
  }

  if (btnPlayDay && sliderHour && valHour) {
    btnPlayDay.addEventListener("click", () => {
      if (dayPlayTimer) {
        clearInterval(dayPlayTimer);
        dayPlayTimer = null;
        btnPlayDay.textContent = "Play Day";
        return;
      }
      btnPlayDay.textContent = "Pause";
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
        btnDroneOverlay.textContent = "Overlay 5cm Campus / Drone Photo";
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
        setStatus("Anchored 5cm custom aerial/drone imagery onto current viewport.");
        setTimeout(clearStatus, 4500);
      };
      reader.readAsDataURL(file);
      ev.target.value = "";
    });
  }

  document.getElementById("btn-reset").addEventListener("click", () => {
    if (dayPlayTimer) {
      clearInterval(dayPlayTimer);
      dayPlayTimer = null;
      if (btnPlayDay) btnPlayDay.textContent = "Play Day";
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
    Object.values(triageChips).forEach(btn => { if (btn) btn.classList.remove("active"); });
    if (!map.getLayer("bhubaneswar-3d-buildings")) return;

    if (filterType === "risk") {
      if (triageChips.risk) triageChips.risk.classList.add("active");
      map.setFilter("bhubaneswar-3d-buildings", [">=", ["get", "t_wb_base"], 32.0]);
      setStatus("Filtered view: Showing Dwellings facing Severe Indoor Wet-Bulb Heat Risk (Twb ≥ 32°C).");
    } else if (filterType === "tin") {
      if (triageChips.tin) triageChips.tin.classList.add("active");
      map.setFilter("bhubaneswar-3d-buildings", ["==", ["get", "material"], "Corrugated Industrial Metal"]);
      setStatus("Filtered view: Showing Uninsulated Corrugated Metal / Tin Roofs.");
    } else if (filterType === "concrete") {
      if (triageChips.concrete) triageChips.concrete.classList.add("active");
      map.setFilter("bhubaneswar-3d-buildings", ["==", ["get", "material"], "Reinforced Concrete Slab"]);
      setStatus("Filtered view: Showing High-Impact Flat Concrete Slabs.");
    } else if (filterType === "green") {
      if (triageChips.green) triageChips.green.classList.add("active");
      map.setFilter("bhubaneswar-3d-buildings", ["==", ["get", "material"], "Green / Vegetated Roof"]);
      setStatus("Filtered view: Showing Protected Living Green Roofs.");
    } else {
      if (triageChips.reset) triageChips.reset.classList.add("active");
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
          "Est_Budget_USD",
          "Indoor_Temp_Drop_C",
          "WetBulb_Relief_C",
          "Latitude",
          "Longitude",
          "Municipal_Status"
        ]
      ];

      features.forEach(f => {
        const p = f.properties || {};
        const area = p.area_m2 || 100.0;
        const litres = (area * 0.25).toFixed(1);
        const cost = (area * 2.50).toFixed(2);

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
          (p.albedo_base || 0.22).toFixed(2),
          (p.albedo_cool || 0.72).toFixed(2),
          `"${(p.recommended_intervention || "").replace(/"/g, '""')}"`,
          litres,
          cost,
          (p.relief_t_in || 0.0).toFixed(1),
          (p.relief_t_wb || 0.0).toFixed(1),
          coords[1].toFixed(5),
          coords[0].toFixed(5),
          `"${(p.action_type || "Coating Approved").replace(/"/g, '""')}"`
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
      setStatus(`Exported ${features.length} Municipal Work Orders to openalbedo_municipal_work_orders.csv.`);
      setTimeout(clearStatus, 5000);
    });
  }

  // --- Right Drawer Inspector Actions ---
  const btnDrawerApprove = document.getElementById("btn-drawer-approve");
  const btnDrawerWorkOrder = document.getElementById("btn-drawer-workorder");

  if (btnDrawerApprove) {
    btnDrawerApprove.addEventListener("click", () => {
      if (!selectedBuildingId) return;
      btnDrawerApprove.style.background = "rgba(16,185,129,0.45)";
      btnDrawerApprove.textContent = "✓ Subsidy Approved";
      setStatus(`✓ Approved Municipal Cool Roof Subsidy & Paint Allowance for ${selectedBuildingId}.`);
      setTimeout(() => {
        btnDrawerApprove.style.background = "rgba(16,185,129,0.2)";
        btnDrawerApprove.textContent = "✓ Approve Subsidy";
      }, 3500);
    });
  }

  if (btnDrawerWorkOrder) {
    btnDrawerWorkOrder.addEventListener("click", () => {
      if (!selectedBuildingId) return;
      const feat = buildingsGeoJSON.features.find(f => f.properties.building_id === selectedBuildingId);
      if (!feat) return;
      const p = feat.properties || {};
      alert(
        `MUNICIPAL WORK ORDER · ${p.building_id}\n` +
        `----------------------------------------\n` +
        `Parcel Name: ${p.name}\n` +
        `Substrate: ${p.material}\n` +
        `Roof Area: ${p.area_m2} m²\n` +
        `Approved Coating: ${p.recommended_intervention}\n` +
        `Coating Volume Needed: ${(p.area_m2 * 0.25).toFixed(1)} Litres\n` +
        `Expected Indoor Relief: -${p.relief_t_in} °C Dry-Bulb / -${p.relief_t_wb} °C Wet-Bulb\n` +
        `Action Rationale: ${p.action_rationale}`
      );
    });
  }

  // --- 12. BYO Google Earth Engine Exporter Modal ---
  const geeModal = document.getElementById("gee-modal");
  const geeOutput = document.getElementById("gee-code-output");
  const btnGeeJs = document.getElementById("btn-gee-js");
  const btnGeePy = document.getElementById("btn-gee-py");
  const btnGeeCopy = document.getElementById("btn-gee-copy");
  let geeLang = "javascript";

  async function refreshGeeScript() {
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

  document.getElementById("btn-gee-modal").addEventListener("click", () => {
    geeModal.classList.add("open");
    refreshGeeScript();
  });
  document.getElementById("gee-modal-close").addEventListener("click", () => {
    geeModal.classList.remove("open");
  });
  geeModal.addEventListener("click", (e) => {
    if (e.target === geeModal) geeModal.classList.remove("open");
  });

  btnGeeJs.addEventListener("click", () => {
    geeLang = "javascript";
    btnGeeJs.classList.add("active");
    btnGeePy.classList.remove("active");
    refreshGeeScript();
  });
  btnGeePy.addEventListener("click", () => {
    geeLang = "python";
    btnGeePy.classList.add("active");
    btnGeeJs.classList.remove("active");
    refreshGeeScript();
  });
  btnGeeCopy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(geeOutput.textContent);
      btnGeeCopy.textContent = "Copied!";
      setTimeout(() => { btnGeeCopy.textContent = "Copy Script"; }, 2000);
    } catch {
      btnGeeCopy.textContent = "Select & Ctrl+C";
    }
  });

  // --- 13. Engine A: OpenAlbedo Dynamic Community Store / Locality Mapper ---
  const commModal = document.getElementById("community-modal");
  const btnPinComm = document.getElementById("btn-pin-community");
  const btnCommSave = document.getElementById("btn-comm-save");
  let pendingPinCoords = null;

  window._openCommunityModalAt = (lat, lon) => {
    pendingPinCoords = { lat, lon };
    document.getElementById("comm-coord-label").textContent = `Coordinates: ${lat.toFixed(5)}, ${lon.toFixed(5)}`;
    document.getElementById("comm-name").value = "";
    document.getElementById("comm-notes").value = "";
    commModal.classList.add("open");
  };

  if (btnPinComm) {
    btnPinComm.addEventListener("click", () => {
      window._openalbedoPinMode = !window._openalbedoPinMode;
      if (window._openalbedoPinMode) {
        map.getCanvas().style.cursor = "crosshair";
        btnPinComm.textContent = "Click Map to Drop Pin (Cancel)";
        setStatus("Click anywhere on the map to add a new Store, Colony, School, or Roof to OpenAlbedo Map.");
      } else {
        map.getCanvas().style.cursor = "";
        btnPinComm.textContent = "+ Pin New Store / Locality";
        clearStatus();
      }
    });
  }

  document.getElementById("comm-modal-close").addEventListener("click", () => commModal.classList.remove("open"));
  commModal.addEventListener("click", (e) => {
    if (e.target === commModal) commModal.classList.remove("open");
  });

  btnCommSave.addEventListener("click", async () => {
    const name = document.getElementById("comm-name").value.trim();
    const category = document.getElementById("comm-category").value;
    const notes = document.getElementById("comm-notes").value.trim();
    if (!name || !pendingPinCoords) return;

    btnCommSave.disabled = true;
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
      setStatus(`Added "${name}" (${category}) live to OpenAlbedo Map — now searchable worldwide!`);
      setTimeout(clearStatus, 5000);
    } catch (err) {
      setStatus(`Failed to save place: ${err.message}`, true);
    } finally {
      btnCommSave.disabled = false;
      btnCommSave.textContent = "Save Live to OpenAlbedo Map";
    }
  });

  // Sidebar Panel Collapse Toggle
  const btnToggleSidebar = document.getElementById("btn-toggle-sidebar");
  const sidebarPanel = document.getElementById("sidebar-panel");
  if (btnToggleSidebar && sidebarPanel) {
    btnToggleSidebar.addEventListener("click", () => {
      sidebarPanel.classList.toggle("collapsed");
      btnToggleSidebar.textContent = sidebarPanel.classList.contains("collapsed") ? "►" : "─";
    });
  }
});
