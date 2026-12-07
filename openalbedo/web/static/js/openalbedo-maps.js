/* OpenAlbedo Maps: the whole world in one script. Free, no key.

   <script src="https://unpkg.com/maplibre-gl@5/dist/maplibre-gl.js"></script>
   <script src="https://unpkg.com/pmtiles@3/dist/pmtiles.js"></script>
   <script src="https://openalbedo.org/sdk/maps.js"></script>
   <script>
     const map = OpenAlbedoMaps.map({ container: "map", center: [85.82, 20.29], zoom: 12 });
   </script>

   The world is split into 511 region files (PMTiles) on Hugging Face. This script loads the
   ones in view as you move. The map squares come straight from Hugging Face, so serving them
   costs nobody anything; the small index of each file comes from our server, which keeps it,
   so a square is one read instead of four. If our website is down the index is read from
   Hugging Face too, and the map keeps working. Below zoom 5, and over any sea or
   place no region covers yet, a free world overview (OpenFreeMap) is drawn; once our own map
   covers the whole screen, the overview stops downloading.

   Buildings: where a region also has an Overture Maps buildings file (OpenStreetMap joined with
   Microsoft and Google Open Buildings), buildings from zoom 13 come from that file instead of
   the base map, which misses most roofs in India and much of Africa and Asia.

   OpenAlbedoMaps.attach(map, options) does the same for a MapLibre map you made yourself.
   OpenAlbedoMaps.file(url) gives the shared pmtiles reader of one map file.
   map.openalbedo.prepare(lon, lat, zoom) reads a place's squares before the map goes there:
   call it when a search result is shown or picked, so the map is drawn the moment it arrives.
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
  const VERSION = "1.5.0"; // also busts cached layer lists when the map style changes
  let protocol = null;

  function ensureProtocol() {
    if (protocol) return;
    if (typeof pmtiles === "undefined") throw new Error("OpenAlbedo Maps needs pmtiles.js (https://unpkg.com/pmtiles@3/dist/pmtiles.js)");
    protocol = new pmtiles.Protocol();
    maplibregl.addProtocol("pmtiles", protocol.tile);
  }

  /* One map square, read the plain way, costs four reads that wait for each other: header and
     root directory, leaf directory, square; each read at huggingface.co is a redirect and then a
     read from its CDN. That took 3-5 s from India. So:
     - the header and directories come from our server (/api/v1/map/file-index), which keeps them;
     - the CDN address a file redirects to is remembered (it is good for about an hour), so a
       square is one read from the CDN;
     - while the index is read, one tiny read at Hugging Face learns that address.
     If our server cannot answer, everything is read from Hugging Face as before. If the file was
     rebuilt and the server's copy is older, the file switches to Hugging Face only. */
  const FIRST_READ = 16384;
  const HF = /^https:\/\/huggingface\.co\//;
  const CDN_KEY = "openalbedo-cdn-v1";
  const lastPart = (u) => new URL(u).pathname.replace(/\/$/, "").split("/").pop();
  const cdnSaved = (() => { try { return JSON.parse(localStorage.getItem(CDN_KEY) || "{}"); } catch (_) { return {}; } })();
  function saveCdn(url, href) {
    const until = Number(new URL(href).searchParams.get("Expires")) * 1000;
    if (!until) return;
    cdnSaved[url] = { href, until };
    try {
      const now = Date.now();
      Object.keys(cdnSaved).forEach((k) => { if (cdnSaved[k].until < now) delete cdnSaved[k]; });
      localStorage.setItem(CDN_KEY, JSON.stringify(cdnSaved));
    } catch (_) { /* private mode: only this page remembers */ }
  }
  const cdnFor = (url) => { const c = cdnSaved[url]; return c && c.until - Date.now() > 120000 ? c.href : null; };

  class FileSource {
    constructor(url, api) {
      this.url = url;
      this.indexUrl = api && HF.test(url) ? `${api}/api/v1/map/file-index/${lastPart(url).replace(/\.pmtiles$/, "")}` : null;
      this.parts = null;    // [start, length] of header and root, metadata and leaf directories
      this.version = null;  // the file's version on Hugging Face, as our server read it
      this.ahead = new Map(); // squares read before the map asked for them (see prepare)
      if (this.indexUrl && !cdnFor(url)) this.learnCdn();
    }
    getKey() { return this.url; }
    learnCdn() {
      fetch(this.url, { headers: { Range: "bytes=0-0" } })
        .then((r) => { if (r.ok && r.url !== this.url) saveCdn(this.url, r.url); }).catch(() => {});
    }
    isIndex(offset, length) {
      if (!this.parts) return offset === 0 && length === FIRST_READ;
      return this.parts.some(([s, n]) => n > 0 && s <= offset && offset + length <= s + n);
    }
    async getBytes(offset, length, signal, etag) {
      const early = this.ahead.get(`${offset}-${length}`);
      if (early) {
        this.ahead.delete(`${offset}-${length}`);
        try { return await early; } catch (_) { /* read it again below */ }
      }
      if (this.indexUrl && this.isIndex(offset, length)) {
        try {
          const r = await fetch(`${this.indexUrl}?offset=${offset}&length=${length}`, { signal });
          if (r.ok) {
            const data = await r.arrayBuffer();
            this.version = r.headers.get("X-OA-Version") || this.version;
            if (offset === 0) {
              const v = new DataView(data), n = (i) => Number(v.getBigUint64(i, true));
              this.parts = [[0, 127], [n(8), n(16)], [n(24), n(32)], [n(40), n(48)]];
            }
            return { data };
          }
        } catch (e) { if (e.name === "AbortError") throw e; }
      }
      return this.fromHuggingFace(offset, length, signal, etag);
    }
    async fromHuggingFace(offset, length, signal, etag) {
      const cdn = cdnFor(this.url);
      const headers = { Range: `bytes=${offset}-${offset + length - 1}` };
      let r;
      try {
        r = await fetch(cdn || this.url, { headers, signal });
      } catch (e) { if (e.name === "AbortError" || !cdn) throw e; }
      if (cdn && (!r || !r.ok)) {   // an address that ran out: ask huggingface.co again
        delete cdnSaved[this.url];
        r = await fetch(this.url, { headers, signal });
      }
      if (!r.ok) throw new Error(`Map file read failed: ${r.status} ${this.url}`);
      if (r.redirected && r.url !== this.url) saveCdn(this.url, r.url);
      if (this.indexUrl && this.version && r.url && lastPart(r.url) !== this.version && lastPart(r.url) !== lastPart(this.url)) {
        // Rebuilt on Hugging Face since our server read its index: read it all there.
        this.indexUrl = null;
        throw new pmtiles.EtagMismatch();
      }
      const got = r.headers.get("ETag") || undefined;
      if (!this.indexUrl && etag && got && got !== etag) throw new pmtiles.EtagMismatch();
      let data = await r.arrayBuffer();
      if (r.status === 200 && data.byteLength > length) data = data.slice(offset, offset + length);
      return { data, etag: this.indexUrl ? undefined : got,
               cacheControl: r.headers.get("Cache-Control") || undefined, expires: r.headers.get("Expires") || undefined };
    }
  }

  /* Reads the square z/x/y now and keeps it for a minute, for a map that is about to show it.
     The directories are walked through pmtiles' own cache, so the map finds them there too. */
  async function readAhead(p, z, x, y) {
    const h = await p.getHeader();
    if (h.specVersion < 3 || z < h.minZoom || z > h.maxZoom) return;
    const id = pmtiles.zxyToTileId(z, x, y);
    let offset = h.rootDirectoryOffset, length = h.rootDirectoryLength;
    for (let depth = 0; depth <= 3; depth++) {
      const entry = pmtiles.findTile(await p.cache.getDirectory(p.source, offset, length, h), id);
      if (!entry) return;
      if (entry.runLength > 0) {
        const start = h.tileDataOffset + entry.offset, key = `${start}-${entry.length}`, src = p.source;
        if (!src.ahead.has(key)) {
          const read = src.fromHuggingFace(start, entry.length);
          read.catch(() => src.ahead.delete(key));
          src.ahead.set(key, read);
          setTimeout(() => src.ahead.delete(key), 60000);
        }
        return;
      }
      offset = h.leafDirectoryOffset + entry.offset;
      length = entry.length;
    }
  }

  const files = new Map();
  /* The one reader of a map file, shared by the map and anything else on the page. */
  function file(url, api) {
    ensureProtocol();
    if (!files.has(url)) {
      const p = new pmtiles.PMTiles(new FileSource(url, (api || SCRIPT_ORIGIN).replace(/\/$/, "")));
      files.set(url, p);
      protocol.add(p);
    }
    return files.get(url);
  }
  /* Opens the connections to Hugging Face and its CDN before the first square is needed. */
  function warmUp(url) {
    if (!cdnFor(url)) fetch(url, { headers: { Range: "bytes=0-0" } }).then((r) => {
      if (r.ok && r.url !== url) saveCdn(url, r.url);
    }).catch(() => {});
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
      file(r.url, api);
      map.addSource(r.id, { type: "vector", url: `pmtiles://${r.url}`, attribution: CREDIT });
      const withBuildings = Boolean(r.buildings_url);
      if (withBuildings) {
        file(absolute(r.buildings_url), api);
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
    // A short wait joins the steps of one wheel zoom; anything longer is time the screen stays empty.
    const schedule = () => { clearTimeout(timer); timer = setTimeout(() => refresh().catch(() => {}), 60); };

    /* The map is about to go to lon, lat at this zoom (a search result is shown or picked): read
       the index and the squares around that point now, so they are there when the map arrives.
       ring 0 reads the middle square, ring 1 the 3x3 squares around it. */
    function prepare(lon, lat, zoom, ring) {
      const z = Math.max(MIN_Z, Math.min(14, Math.floor(zoom || 12)));
      const n = 2 ** z, rr = ring === undefined ? 1 : ring;
      const x0 = Math.floor((lon + 180) / 360 * n);
      const y0 = Math.floor((1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 * n);
      const hits = regions.filter((r) => (r.boxes || r.bounds[2] - r.bounds[0] < 300) && contains(r, lon, lat))
        .sort((a, b) => area(a) - area(b)).slice(0, 2);
      hits.forEach((r) => {
        const urls = [r.url];
        if (r.buildings_url && z >= 13) urls.push(absolute(r.buildings_url));
        urls.forEach((u) => {
          const p = file(u, api);
          for (let dx = -rr; dx <= rr; dx++) for (let dy = -rr; dy <= rr; dy++) {
            const y = y0 + dy;
            if (y >= 0 && y < n) readAhead(p, z, (x0 + dx + n) % n, y).catch(() => {});
          }
        });
      });
    }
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
        // The smallest file: opens the connections to Hugging Face before anyone searches.
        warmUp(regions.reduce((a, b) => (b.size_mb < a.size_mb ? b : a)).url);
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
      prepare,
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

  global.OpenAlbedoMaps = { map: makeMap, attach, file, version: VERSION };
})(window);
