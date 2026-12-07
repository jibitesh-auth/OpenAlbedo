/* OpenAlbedo Maps: the whole world in one script. Free, no key.

   <script src="https://unpkg.com/maplibre-gl@5/dist/maplibre-gl.js"></script>
   <script src="https://unpkg.com/pmtiles@3/dist/pmtiles.js"></script>
   <script src="https://openalbedo.org/sdk/maps.js"></script>
   <script>
     const map = OpenAlbedoMaps.map({ container: "map", center: [85.82, 20.29], zoom: 12 });
   </script>

   The world is split into 504 region files (PMTiles) on Hugging Face. This script loads the
   ones in view as you move, straight from Hugging Face, so a map keeps working even when
   our website is down and costs nobody anything to serve. Below zoom 5, and over any sea or
   place no region covers yet, a free world overview (OpenFreeMap) is drawn; once our own map
   covers the whole screen, the overview stops downloading.

   Buildings: where a region also has an Overture Maps buildings file (OpenStreetMap joined with
   Microsoft and Google Open Buildings), buildings from zoom 13 come from that file instead of
   the base map, which misses most roofs in India and much of Africa and Asia.

   OpenAlbedoMaps.attach(map, options) does the same for a MapLibre map you made yourself.
   Options: theme "light" | "dark", api (our origin, found automatically), onStatus(text, region).
   Show "OpenAlbedo Maps · © OpenStreetMap contributors" wherever the map appears, and
   "Overture Maps Foundation" where buildings files are shown; the attribution control does it
   for you. */
(function (global) {
  "use strict";
  const SCRIPT_ORIGIN = (() => {
    try { return new URL(document.currentScript.src).origin; } catch (_) { return location.origin; }
  })();
  const OVERVIEW = "https://tiles.openfreemap.org/styles/liberty";
  const MIN_Z = 5, MAX_LOADED = 8, MAX_IN_VIEW = 4;
  const CREDIT = "OpenAlbedo Maps · © OpenStreetMap contributors";
  const CREDIT_BUILDINGS = "Overture Maps Foundation";
  const VERSION = "1.4.0"; // also busts cached layer lists when the map style changes
  let protocolAdded = false;

  function ensureProtocol() {
    if (protocolAdded) return;
    if (typeof pmtiles === "undefined") throw new Error("OpenAlbedo Maps needs pmtiles.js (https://unpkg.com/pmtiles@3/dist/pmtiles.js)");
    maplibregl.addProtocol("pmtiles", new pmtiles.Protocol().tile);
    protocolAdded = true;
  }

  // A region that crosses the 180th meridian comes with one box per part ("boxes").
  const boxesOf = (r) => r.boxes || [r.bounds];
  const area = (r) => boxesOf(r).reduce((s, x) => s + (x[2] - x[0]) * (x[3] - x[1]), 0);
  const intersects = (r, b) => boxesOf(r).some((x) => !(x[2] < b.getWest() || x[0] > b.getEast() || x[3] < b.getSouth() || x[1] > b.getNorth()));
  const contains = (r, lon, lat) => boxesOf(r).some((x) => x[0] <= lon && lon <= x[2] && x[1] <= lat && lat <= x[3]);

  function attach(map, options) {
    ensureProtocol();
    const o = options || {};
    const opts = { theme: o.theme || "light", api: o.api || SCRIPT_ORIGIN, onStatus: o.onStatus || null };
    const api = opts.api.replace(/\/$/, "");
    let regions = [], theme = opts.theme, baseIds = [], baseHidden = false;
    const loaded = new Map(); // region id -> last used
    const owned = new Set();  // layer ids we added
    const tpl = {};

    const say = (text, region) => { if (opts.onStatus) opts.onStatus(text, region || null); };

    // Two templates per theme: with and without a buildings file.
    async function layersFor(t, withBuildings) {
      const key = `${t}|${withBuildings ? 1 : 0}`;
      if (!tpl[key]) {
        const b = withBuildings ? "&buildings=BLD" : "";
        tpl[key] = (await (await fetch(`${api}/api/v1/map/layers?theme=${t}&source=SRC${b}&v=${VERSION}`)).json()).layers;
      }
      return tpl[key];
    }
    const buildingsId = (id) => `${id}-buildings`;
    const cloneFor = (layers, id) => JSON.parse(JSON.stringify(layers)
      .replaceAll('"BLD"', JSON.stringify(buildingsId(id)))
      .replaceAll('"SRC"', JSON.stringify(id)).replaceAll('"SRC-', `"${id}-`));
    const absolute = (url) => new URL(url, api + "/").href; // a server's own file comes as /tiles/...

    // Our fills and lines go just above the overview, under anything the app added; our
    // labels go on top of everything.
    function firstAppLayer() {
      return (map.getStyle().layers || []).map((l) => l.id).find((id) => !baseIds.includes(id) && !owned.has(id));
    }

    async function addRegion(r) {
      if (map.getSource(r.id)) { loaded.set(r.id, Date.now()); return; }
      map.addSource(r.id, { type: "vector", url: `pmtiles://${r.url}`, attribution: CREDIT });
      const withBuildings = Boolean(r.buildings_url);
      if (withBuildings) {
        map.addSource(buildingsId(r.id), { type: "vector", url: `pmtiles://${absolute(r.buildings_url)}`, attribution: CREDIT_BUILDINGS });
      }
      const before = firstAppLayer();
      cloneFor(await layersFor(theme, withBuildings), r.id).forEach((l) => {
        // One layer this MapLibre version cannot draw must not take the rest of the map with it.
        try { map.addLayer(l, l.type === "symbol" ? undefined : before); owned.add(l.id); } catch (_) { /* skipped */ }
      });
      loaded.set(r.id, Date.now());
    }
    function removeRegion(id) {
      const mine = [id, buildingsId(id)];
      (map.getStyle().layers || []).filter((l) => mine.includes(l.source)).forEach((l) => { map.removeLayer(l.id); owned.delete(l.id); });
      mine.forEach((s) => { if (map.getSource(s)) map.removeSource(s); });
      loaded.delete(id);
    }

    // Our tiles draw no land fill of their own: the land colour is the style's background.
    const LAND = { light: "#f6f4ef", dark: "#161719" };
    const bgOriginal = {};
    function paintBackground() {
      baseIds.forEach((id) => {
        const l = map.getLayer(id);
        if (!l || l.type !== "background") return;
        if (!(id in bgOriginal)) bgOriginal[id] = map.getPaintProperty(id, "background-color");
        map.setPaintProperty(id, "background-color", baseHidden ? LAND[theme] || LAND.light : bgOriginal[id]);
      });
    }
    function setBaseHidden(hide) {
      if (hide === baseHidden) return;
      baseHidden = hide;
      // Hidden layers fetch no tiles: once our map fills the screen the overview costs nothing.
      baseIds.forEach((id) => {
        const l = map.getLayer(id);
        if (l && l.type !== "background") map.setLayoutProperty(id, "visibility", hide ? "none" : "visible");
      });
      paintBackground();
    }

    async function refresh() {
      if (!regions.length) return;
      const z = map.getZoom(), b = map.getBounds(), c = map.getCenter();
      if (z < MIN_Z) { setBaseHidden(false); say("Search a place or zoom in"); return; }
      const inView = regions.filter((r) => (r.boxes || r.bounds[2] - r.bounds[0] < 300) && intersects(r, b))
        .sort((x, y) => area(x) - area(y)).slice(0, MAX_IN_VIEW);
      for (const r of inView) await addRegion(r);
      if (loaded.size > MAX_LOADED) {
        [...loaded.entries()].sort((x, y) => x[1] - y[1]).slice(0, loaded.size - MAX_LOADED)
          .filter(([id]) => !inView.some((r) => r.id === id)).forEach(([id]) => removeRegion(id));
      }
      const corners = [[b.getWest(), b.getSouth()], [b.getWest(), b.getNorth()], [b.getEast(), b.getSouth()], [b.getEast(), b.getNorth()], [c.lng, c.lat]];
      const covered = corners.every(([x, y]) => inView.some((r) => contains(r, x, y)));
      // Hide the world overview only once our tiles are on screen; hiding it the moment a
      // region is added left a blank screen until its first tiles arrived.
      const token = ++hideToken;
      if (!covered) setBaseHidden(false);
      else if (map.areTilesLoaded()) setBaseHidden(true);
      else map.once("idle", () => { if (token === hideToken) setBaseHidden(true); });
      const here = inView.find((r) => contains(r, c.lng, c.lat));
      say(here ? here.name : "This area is not in OpenAlbedo Maps yet. The world overview is shown.", here);
    }
    let timer, hideToken = 0;
    const schedule = () => { clearTimeout(timer); timer = setTimeout(() => refresh().catch(() => {}), 200); };
    // While the map flies far or zooms out, our regions under it are not loaded yet: show the
    // world overview so the screen is never empty.
    map.on("move", () => {
      if (baseHidden && map.getZoom() < 10) { hideToken++; setBaseHidden(false); }
    });

    // The base style's own layers, read the moment the style is parsed: before "load", so
    // before the app has added layers of its own.
    const readBase = () => { if (!baseIds.length) baseIds = (map.getStyle().layers || []).map((l) => l.id); };
    if (map.isStyleLoaded()) readBase(); else map.once("style.load", readBase);

    async function start() {
      readBase();
      try {
        const m = await (await fetch(`${api}/api/v1/map/regions`)).json();
        regions = m.regions || [];
        if (!regions.length) { say(m.building ? "The map index is being built. Try again in a minute." : "The map index is not available right now."); return; }
        await refresh();
      } catch (_) { say("The map index could not be loaded. Check your connection."); }
    }
    if (map.isStyleLoaded()) start(); else map.once("load", start);
    map.on("moveend", schedule);

    return {
      get theme() { return theme; },
      async setTheme(t) {
        if (t === theme) return;
        theme = t;
        [...loaded.keys()].forEach(removeRegion);
        paintBackground();
        await refresh();
      },
      refresh,
      regions: () => regions.slice(),
    };
  }

  function makeMap(options) {
    const o = Object.assign({ zoom: 2, center: [15, 22], theme: "light" }, options || {});
    const { theme, api, onStatus, ...mapOpts } = o;
    const map = new maplibregl.Map(Object.assign({ style: OVERVIEW, attributionControl: { compact: true } }, mapOpts));
    map.openalbedo = attach(map, { theme, api, onStatus });
    return map;
  }

  global.OpenAlbedoMaps = { map: makeMap, attach, version: VERSION };
})(window);
