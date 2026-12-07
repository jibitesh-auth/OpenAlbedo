/* A live 3D city: our own map file (PMTiles on Hugging Face) for the place, buildings raised to
   their mapped height, turning slowly. Used wherever a page shows the product instead of a picture.

   <div data-live-city data-lon="-74.011" data-lat="40.7075" data-zoom="15.2"
        data-ground="satellite|dark"><div data-live-city-map></div></div>

   Loads only when the element comes near the screen; until then (or if loading fails)
   the element keeps its CSS background. Adds .is-ready once the map has drawn. */
(() => {
  "use strict";
  if (typeof maplibregl === "undefined" || typeof pmtiles === "undefined" || !("IntersectionObserver" in window)) return;
  const reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  let protocolAdded = false;

  const ESRI = {
    type: "raster", tileSize: 256, maxzoom: 18,
    tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
    attribution: "Imagery © Esri, Maxar, Earthstar Geographics",
  };
  const height = ["coalesce", ["get", "render_height"], 8];

  async function start(el) {
    const lon = Number(el.dataset.lon), lat = Number(el.dataset.lat);
    const satellite = el.dataset.ground === "satellite";
    if (!protocolAdded) { maplibregl.addProtocol("pmtiles", new pmtiles.Protocol().tile); protocolAdded = true; }

    const style = await fetch(`/api/v1/map/style.json?lon=${lon}&lat=${lat}&theme=dark`, { cache: "no-cache" }).then((r) => r.json());
    if (!style.sources || !style.sources.openalbedo) return;
    style.layers = style.layers.filter((l) => l.id !== "openalbedo-building" && l.id !== "openalbedo-building-3d");
    if (satellite) {
      // Real ground from the air, with only labels from our map on top.
      style.sources.esri = ESRI;
      style.layers = [{ id: "ground", type: "raster", source: "esri" }, ...style.layers.filter((l) => l.type === "symbol")];
    }
    style.layers.push({
      id: "live-buildings", type: "fill-extrusion", source: "openalbedo", "source-layer": "building", minzoom: 13,
      paint: {
        "fill-extrusion-color": satellite
          ? ["interpolate", ["linear"], height, 0, "#f3efe6", 30, "#ffffff"]
          : ["interpolate", ["linear"], height, 0, "#3a3a3e", 60, "#6e6e75", 200, "#e6e6ea"],
        "fill-extrusion-height": height,
        "fill-extrusion-base": ["coalesce", ["get", "render_min_height"], 0],
        "fill-extrusion-opacity": satellite ? 0.88 : 0.95,
      },
    });

    const map = new maplibregl.Map({
      container: el.querySelector("[data-live-city-map]"), style, interactive: false,
      center: [lon, lat], zoom: Number(el.dataset.zoom || 15.2),
      pitch: Number(el.dataset.pitch || 62), bearing: Number(el.dataset.bearing || -30),
      attributionControl: { compact: true },
    });
    map.on("load", () => {
      el.classList.add("is-ready");
      if (reduceMotion) return;
      let visible = true;
      new IntersectionObserver((e) => { visible = e[0].isIntersecting; }).observe(el);
      const turn = () => { if (visible) map.setBearing(map.getBearing() + 0.04); requestAnimationFrame(turn); };
      requestAnimationFrame(turn);
    });
  }

  // A still of the same spot (one satellite tile, about 20 KB) shows at once, so the frame
  // is never an empty dark box while the 3D map loads.
  function poster(el) {
    const host = el.querySelector("[data-live-city-map]");
    if (!host || el.dataset.ground !== "satellite") return;
    const z = Math.max(1, Math.floor(Number(el.dataset.zoom || 16)) - 1);
    const lat = Number(el.dataset.lat) * Math.PI / 180, n = 2 ** z;
    const x = Math.floor((Number(el.dataset.lon) + 180) / 360 * n);
    const y = Math.floor((1 - Math.log(Math.tan(lat) + 1 / Math.cos(lat)) / Math.PI) / 2 * n);
    const still = document.createElement("div");
    still.className = "live-still";
    still.style.backgroundImage = `url("https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/${z}/${y}/${x}")`;
    host.parentNode.insertBefore(still, host);
  }

  document.querySelectorAll("[data-live-city]").forEach((el) => {
    poster(el);
    const near = new IntersectionObserver((entries) => {
      if (!entries[0].isIntersecting) return;
      near.disconnect();
      start(el).catch(() => { /* keep the still background */ });
    }, { rootMargin: "400px 0px" });
    near.observe(el);
  });
})();
