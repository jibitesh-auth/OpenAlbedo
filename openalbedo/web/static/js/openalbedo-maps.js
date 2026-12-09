/* OpenAlbedo Maps: the whole world in one script. Free, no key.

   <script src="https://unpkg.com/maplibre-gl@5/dist/maplibre-gl.js"></script>
   <script src="https://unpkg.com/pmtiles@3/dist/pmtiles.js"></script>
   <script src="https://openalbedo.org/sdk/maps.js"></script>
   <script>
     const map = OpenAlbedoMaps.map({ container: "map", center: [85.82, 20.29], zoom: 12 });
   </script>

   The world is split into 511 region files (PMTiles) on Hugging Face. They are drawn as one map
   source, openalbedo://, with one set of style layers added when the map starts; each square is
   read from the region files under it, and where two files meet their squares are joined. The
   squares come straight from Hugging Face, so serving them costs nobody anything; the small
   index of each file comes from our server, which keeps it, so a square is one read instead of
   four. If our website is down the index is read from Hugging Face too, and the map keeps working.

   The world overview (every zoom up to 8, and any sea or place no region covers) is our own
   world file on Hugging Face, drawn with the same style; until that file is published it is
   OpenFreeMap's. Once our regions cover the whole screen, the overview stops downloading.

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
  const MIN_Z = 5;
  const CREDIT = "OpenAlbedo Maps · © OpenStreetMap contributors";
  const CREDIT_BUILDINGS = "Overture Maps Foundation";
  const CREDIT_LANDCOVER = "ESA WorldCover 2021 (CC BY 4.0)";
  const VERSION = "2.1.0"; // also busts cached layer lists when the map style changes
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
  const LEARN_WAIT_MS = 1500;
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
      this.learning = null;   // the one lookup of the CDN address under way
      if (this.indexUrl && !cdnFor(url)) this.learnCdn();
    }
    getKey() { return this.url; }
    learnCdn() {
      if (!this.learning) {
        this.learning = fetch(this.url, { headers: { Range: "bytes=0-0" } })
          .then((r) => { if (r.ok && r.url !== this.url) saveCdn(this.url, r.url); }).catch(() => {})
          .finally(() => { this.learning = null; });
      }
      return this.learning;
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
      // Redirects at huggingface.co answer one after another: ten squares asked there at once
      // took 2-3 s. So squares wait for the one lookup of the CDN address (at most LEARN_WAIT_MS)
      // and then all go to the CDN together.
      if (!cdnFor(this.url) && HF.test(this.url)) {
        await Promise.race([this.learnCdn(), new Promise((r) => setTimeout(r, LEARN_WAIT_MS))]);
      }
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
  const boxHits = (r, w, s, e, n) => boxesOf(r).some((x) => !(x[2] < w || x[0] > e || x[3] < s || x[1] > n));
  const intersects = (r, b) => boxHits(r, b.getWest(), b.getSouth(), b.getEast(), b.getNorth());
  const contains = (r, lon, lat) => boxesOf(r).some((x) => x[0] <= lon && lon <= x[2] && x[1] <= lat && lat <= x[3]);
  const usable = (r) => Boolean(r.boxes) || r.bounds[2] - r.bounds[0] < 300;

  /* --- One map square from the squares of several files, joined layer by layer -------------
     Map squares are Mapbox Vector Tiles (protobuf). Where region files meet, both have a square
     for the same place; each has a "transportation" layer, a "place" layer and so on. A square
     holding two layers of one name would draw only one of them, so features of each name are
     put into one layer, their keys and values renumbered into one table. Geometry is copied as
     it is. */
  const td = new TextDecoder(), te = new TextEncoder();
  function varint(b, p) { let v = 0, m = 1, x; do { x = b[p.i++]; v += (x & 0x7f) * m; m *= 128; } while (x & 0x80); return v; }
  function eachField(b, start, end, fn) {
    const p = { i: start };
    while (p.i < end) {
      const key = varint(b, p), f = Math.floor(key / 8), t = key & 7, s = p.i;
      if (t === 2) { const n = varint(b, p); fn(f, t, p.i, p.i + n); p.i += n; continue; }
      if (t === 0) varint(b, p);
      else if (t === 1) p.i += 8;
      else if (t === 5) p.i += 4;
      else throw new Error("Not a vector tile");
      fn(f, t, s, p.i);
    }
  }
  class Out {
    constructor() { this.parts = []; this.n = 0; }
    bytes(u) { this.parts.push(u); this.n += u.length; return this; }
    varint(v) { const a = []; while (v >= 128) { a.push((v % 128) | 128); v = Math.floor(v / 128); } a.push(v); return this.bytes(Uint8Array.from(a)); }
    key(f, t) { return this.varint(f * 8 + t); }
    field(f, u) { return this.key(f, 2).varint(u.length).bytes(u); }
    raw(f, t, b, s, e) { return t === 2 ? this.field(f, b.subarray(s, e)) : this.key(f, t).bytes(b.subarray(s, e)); }
    done() { const r = new Uint8Array(this.n); let o = 0; for (const p of this.parts) { r.set(p, o); o += p.length; } return r; }
  }
  function readLayers(b) {
    const layers = [];
    eachField(b, 0, b.length, (f, t, s, e) => {
      if (f !== 3 || t !== 2) return;
      const L = { raw: b.subarray(s, e), name: "", extent: 4096, version: 2, keys: [], values: [], features: [] };
      eachField(b, s, e, (lf, lt, ls, le) => {
        if (lf === 1) L.name = td.decode(b.subarray(ls, le));
        else if (lf === 2) L.features.push(b.subarray(ls, le));
        else if (lf === 3) L.keys.push(td.decode(b.subarray(ls, le)));
        else if (lf === 4) L.values.push(b.subarray(ls, le));
        else if (lf === 5) L.extent = varint(b, { i: ls });
        else if (lf === 15) L.version = varint(b, { i: ls });
      });
      layers.push(L);
    });
    return layers;
  }
  function writeLayer(L) {
    const o = new Out().key(15, 0).varint(L.version).field(1, te.encode(L.name));
    L.features.forEach((f) => o.field(2, f));
    L.keys.forEach((k) => o.field(3, te.encode(k)));
    L.values.forEach((v) => o.field(4, v));
    return o.key(5, 0).varint(L.extent).done();
  }
  function joinLayers(list) {
    const J = { name: list[0].name, version: list[0].version, extent: list[0].extent, keys: [], values: [], features: [] };
    const kAt = new Map(), vAt = new Map();
    list.filter((L) => L.extent === J.extent).forEach((L) => {
      const km = L.keys.map((k) => { if (!kAt.has(k)) { kAt.set(k, J.keys.length); J.keys.push(k); } return kAt.get(k); });
      const vm = L.values.map((v) => {
        const id = String.fromCharCode.apply(null, v);
        if (!vAt.has(id)) { vAt.set(id, J.values.length); J.values.push(v); }
        return vAt.get(id);
      });
      L.features.forEach((fb) => {
        const o = new Out();
        eachField(fb, 0, fb.length, (f, t, s, e) => {
          if (f !== 2 || t !== 2) { o.raw(f, t, fb, s, e); return; }
          const p = { i: s }, tags = new Out();
          for (let n = 0; p.i < e; n++) { const v = varint(fb, p); tags.varint(n % 2 ? vm[v] : km[v]); }
          o.field(2, tags.done());
        });
        J.features.push(o.done());
      });
    });
    return J;
  }
  /* parts: [{ data, drop: Set of layer names to leave out, rename: { from: to } }] */
  function joinTiles(parts) {
    const byName = new Map();
    parts.forEach(({ data, drop, rename }) => readLayers(data).forEach((L) => {
      if (drop && drop.has(L.name)) return;
      if (rename && rename[L.name]) { L.name = rename[L.name]; L.raw = null; }
      if (!byName.has(L.name)) byName.set(L.name, []);
      byName.get(L.name).push(L);
    }));
    const o = new Out();
    byName.forEach((list) => o.field(3, list.length > 1 ? writeLayer(joinLayers(list)) : list[0].raw || writeLayer(list[0])));
    return o.done();
  }

  /* --- The whole world as one map source: openalbedo://<map>/{z}/{x}/{y} -------------------
     One source and one set of style layers for every region, added once when the map starts:
     a jump to the other side of the world adds no layers, so MapLibre asks for the squares at
     once. Each square comes from the region files under it (the smallest first, at most
     MAX_FILES_PER_TILE); where a region has an Overture buildings file, its buildings take the
     place of the base map's from zoom BUILDINGS_Z. */
  const MAX_FILES_PER_TILE = 6, BUILDINGS_Z = 13, DROP_BUILDING = new Set(["building"]);
  const worlds = new Map();
  let worldCount = 0, worldProtocol = false;
  function tileBox(z, x, y) {
    const n = 2 ** z, lon = (i) => i / n * 360 - 180;
    const lat = (j) => Math.atan(Math.sinh(Math.PI * (1 - 2 * j / n))) * 180 / Math.PI;
    return [lon(x), lat(y + 1), lon(x + 1), lat(y)];
  }
  /* world.cells: zoom-7 square -> regions whose true outline touches it (from the index);
     regions without an outline are tested by their box only. */
  function indexCells(world, manifest) {
    const cz = manifest.cell_zoom || 7, cells = new Map(), loose = [];
    world.regions.forEach((r) => {
      if (!r.cells) { loose.push(r); return; }
      r.cells.forEach((c) => { if (!cells.has(c)) cells.set(c, []); cells.get(c).push(r); });
    });
    Object.assign(world, { cz, cells, loose });
  }
  function regionsForTile(world, z, x, y) {
    const [w, s, e, n] = tileBox(z, x, y);
    let pool = world.regions;
    if (world.cells) {
      const found = new Set(world.loose), cz = world.cz, N = 2 ** cz;
      const k = z >= cz ? 1 : 2 ** (cz - z), x0 = z >= cz ? x >> (z - cz) : x * k, y0 = z >= cz ? y >> (z - cz) : y * k;
      for (let i = 0; i < k; i++) for (let j = 0; j < k; j++) (world.cells.get((x0 + i) * N + y0 + j) || []).forEach((r) => found.add(r));
      pool = [...found];
    }
    return pool.filter((r) => usable(r) && boxHits(r, w, s, e, n) && z <= (r.maxzoom === undefined ? 14 : r.maxzoom))
      .sort((a, b) => area(a) - area(b)).slice(0, MAX_FILES_PER_TILE);
  }
  async function worldTile(params, abortController) {
    const m = /^openalbedo:\/\/(\d+)\/(\d+)\/(\d+)\/(\d+)/.exec(params.url);
    const world = m && worlds.get(+m[1]);
    if (!world) throw new Error(`Unknown OpenAlbedo map square ${params.url}`);
    const z = +m[2], x = +m[3], y = +m[4], signal = abortController && abortController.signal;
    const reads = [];
    const read = (url, r, buildings) => reads.push(file(url, world.api).getZxy(z, x, y, signal)
      .then((t) => t && { data: new Uint8Array(t.data), id: r.id, buildings })
      .catch((e) => { if (e && e.name === "AbortError") throw e; return null; }));
    regionsForTile(world, z, x, y).forEach((r) => {
      read(r.url, r, false);
      if (r.buildings_url && z >= BUILDINGS_Z) read(world.absolute(r.buildings_url), r, true);
    });
    const got = (await Promise.all(reads)).filter(Boolean);
    if (!got.length) return { data: new Uint8Array() };
    const withBuildings = new Set(got.filter((g) => g.buildings).map((g) => g.id));
    if (got.length === 1 && !withBuildings.size) return { data: got[0].data };
    return { data: joinTiles(got.map((g) => (g.buildings ? { data: g.data, rename: { buildings: "building" } }
      : { data: g.data, drop: withBuildings.has(g.id) ? DROP_BUILDING : null }))) };
  }

  const LAND = { light: "#f6f4ef", dark: "#161719" };
  const GLYPHS = "https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf";
  const SPRITE = "https://tiles.openfreemap.org/sprites/ofm_f384/ofm";
  // Until our own world overview file is published, the overview's squares come from
  // OpenFreeMap (same OpenMapTiles schema), drawn with our own style.
  const OPENFREEMAP = "https://tiles.openfreemap.org/planet";
  const OPENFREEMAP_CREDIT = "OpenFreeMap © OpenMapTiles · © OpenStreetMap contributors";
  const SRC = "openalbedo", OVER = "openalbedo-overview", OVERVIEW_MAX_Z = 8;
  // Land cover under everything (ESA WorldCover): the desert, forest and fields where
  // OpenStreetMap drew nothing, so no land is plain white.
  const LC = "openalbedo-landcover";

  function attach(map, options) {
    ensureProtocol();
    if (!worldProtocol) { maplibregl.addProtocol("openalbedo", worldTile); worldProtocol = true; }
    const o = options || {};
    const opts = { theme: o.theme || "light", api: o.api || SCRIPT_ORIGIN, onStatus: o.onStatus || null, overview: Boolean(o.overview) };
    const api = opts.api.replace(/\/$/, "");
    const absolute = (url) => new URL(url, api + "/").href; // a server's own file comes as /tiles/...
    const worldId = ++worldCount;
    const world = { regions: [], api, absolute };
    worlds.set(worldId, world);
    let regions = [], theme = opts.theme, baseIds = [], baseHidden = false, minZ = MIN_Z, manifest = null;
    const owned = new Set();     // our region layers
    const overIds = new Set();   // our overview layers (part of the base)
    const lcIds = new Set();     // land cover: under the overview and our regions, never hidden
    const tpl = {};

    const say = (text, region) => { if (opts.onStatus) opts.onStatus(text, region || null); };

    async function layersFor(t) {
      if (!tpl[t]) tpl[t] = (await (await fetch(`${api}/api/v1/map/layers?theme=${t}&source=SRC&v=${VERSION}`)).json()).layers;
      return tpl[t];
    }
    async function landcoverLayersFor(t) {
      const key = `lc-${t}`;
      if (!tpl[key]) {
        const all = (await (await fetch(`${api}/api/v1/map/layers?theme=${t}&source=SRC&landcover=${LC}&v=${VERSION}`)).json()).layers;
        tpl[key] = all.filter((l) => l.source === LC);
      }
      return tpl[key];
    }
    const cloneFor = (layers, id) => JSON.parse(JSON.stringify(layers)
      .replaceAll('"SRC"', JSON.stringify(id)).replaceAll('"SRC-', `"${id}-`));
    const tryAdd = (l, before, set) => {
      // One layer this MapLibre version cannot draw must not take the rest of the map with it.
      try { map.addLayer(l, before); set.add(l.id); } catch (_) { /* skipped */ }
    };

    // Our fills and lines go just above the overview, under anything the app added; our
    // labels go on top of everything.
    function firstAppLayer() {
      return (map.getStyle().layers || []).map((l) => l.id).find((id) => !baseIds.includes(id) && !owned.has(id) && !lcIds.has(id));
    }
    // Land cover goes right above the base style's background, under every other layer.
    function aboveBackground() {
      return (map.getStyle().layers || []).find((l) => l.type !== "background" && !lcIds.has(l.id))?.id;
    }
    async function addLandcoverLayers() {
      if (!map.getSource(LC)) return;
      const before = aboveBackground();
      (await landcoverLayersFor(theme)).forEach((l) => tryAdd(l, before, lcIds));
    }

    async function addOverviewLayers() {
      const before = firstAppLayer();
      cloneFor(await layersFor(theme), OVER).forEach((l) => tryAdd(l, before, overIds));
      overIds.forEach((id) => { if (!baseIds.includes(id)) baseIds.push(id); });
      if (baseHidden) overIds.forEach((id) => map.setLayoutProperty(id, "visibility", "none"));
    }
    async function addWorldLayers() {
      const before = firstAppLayer();
      cloneFor(await layersFor(theme), SRC).forEach((l) => tryAdd(l, l.type === "symbol" ? undefined : before, owned));
    }
    function removeLayers(ids) {
      ids.forEach((id) => { if (map.getLayer(id)) map.removeLayer(id); });
      baseIds = baseIds.filter((id) => !ids.has(id));
      ids.clear();
    }

    // Our tiles draw no land fill of their own: the land colour is the style's background.
    const bgOriginal = {};
    function paintBackground() {
      baseIds.forEach((id) => {
        const l = map.getLayer(id);
        if (!l || l.type !== "background") return;
        if (opts.overview) { map.setPaintProperty(id, "background-color", LAND[theme] || LAND.light); return; }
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
      const here = regions.filter((r) => usable(r) && contains(r, c.lng, c.lat)).sort((x, y) => area(x) - area(y))[0];
      if (z < minZ) {
        hideToken++;
        setBaseHidden(false);
        say(here && z >= MIN_Z ? here.name : "Search a place or zoom in", z >= MIN_Z ? here : null);
        return;
      }
      const inView = regions.filter((r) => usable(r) && intersects(r, b));
      const corners = [[b.getWest(), b.getSouth()], [b.getWest(), b.getNorth()], [b.getEast(), b.getSouth()], [b.getEast(), b.getNorth()], [c.lng, c.lat]];
      const covered = corners.every(([x, y]) => inView.some((r) => contains(r, x, y)));
      // Hide the world overview only once our tiles are on screen; hiding it the moment the map
      // stopped left a blank screen until the first tiles arrived.
      const token = ++hideToken;
      if (!covered) setBaseHidden(false);
      else if (map.areTilesLoaded()) setBaseHidden(true);
      else map.once("idle", () => { if (token === hideToken) setBaseHidden(true); });
      say(here ? here.name : "This area is not in OpenAlbedo Maps yet. The world overview is shown.", here);
    }
    let timer, hideToken = 0;
    // A short wait joins the steps of one wheel zoom.
    const schedule = () => { clearTimeout(timer); timer = setTimeout(() => refresh().catch(() => {}), 60); };

    /* The map is about to go to lon, lat at this zoom (a search result is shown or picked): read
       the index and the squares around that point now, so they are there when the map arrives.
       ring 0 reads the middle square, ring 1 the 3x3 squares around it. */
    function prepare(lon, lat, zoom, ring) {
      const z = Math.min(14, Math.floor(zoom || 12));
      if (z < minZ) return;
      const n = 2 ** z, rr = ring === undefined ? 1 : ring;
      const x0 = Math.floor((lon + 180) / 360 * n);
      const y0 = Math.floor((1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 * n);
      const hits = regions.filter((r) => usable(r) && contains(r, lon, lat))
        .sort((a, b) => area(a) - area(b)).slice(0, 2);
      hits.forEach((r) => {
        const urls = [r.url];
        if (r.buildings_url && z >= BUILDINGS_Z) urls.push(absolute(r.buildings_url));
        urls.forEach((u) => {
          const p = file(u, api);
          for (let dx = -rr; dx <= rr; dx++) for (let dy = -rr; dy <= rr; dy++) {
            const y = y0 + dy;
            if (y >= 0 && y < n) readAhead(p, z, (x0 + dx + n) % n, y).catch(() => {});
          }
        });
      });
    }
    // While the map flies far or zooms out, our squares under it are not loaded yet: show the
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
        manifest = await (await fetch(`${api}/api/v1/map/regions`)).json();
        regions = manifest.regions || [];
        world.regions = regions;
        indexCells(world, manifest);
        const ov = manifest.overview, lc = manifest.landcover;
        if (lc && lc.url) {
          const url = absolute(lc.url);
          file(url, api);
          map.addSource(LC, { type: "vector", url: `pmtiles://${url}`, attribution: CREDIT_LANDCOVER });
          await addLandcoverLayers();
        }
        if (opts.overview) {
          if (ov && ov.url) {
            const url = absolute(ov.url);
            file(url, api);
            map.addSource(OVER, { type: "vector", url: `pmtiles://${url}`, attribution: CREDIT });
            // Our overview holds every region up to its last zoom: regions are read only above it.
            minZ = Math.max(MIN_Z, (ov.maxzoom || 8) + 1);
          } else {
            // Only up to OVERVIEW_MAX_Z, drawn larger above it: after a jump the overview fills the
            // screen with one or two squares instead of competing with ours for the connection.
            let src = { type: "vector", url: OPENFREEMAP, attribution: OPENFREEMAP_CREDIT };
            try {
              const tj = await (await fetch(OPENFREEMAP)).json();
              if (tj.tiles) src = { type: "vector", tiles: tj.tiles, minzoom: 0, maxzoom: OVERVIEW_MAX_Z, attribution: OPENFREEMAP_CREDIT };
            } catch (_) { /* the full overview, then */ }
            map.addSource(OVER, src);
          }
          await addOverviewLayers();
        }
        if (!regions.length) { say(manifest.building ? "The map index is being built. Try again in a minute." : "The map index is not available right now."); return; }
        const credit = manifest.buildings_count ? `${CREDIT} · ${CREDIT_BUILDINGS}` : CREDIT;
        map.addSource(SRC, { type: "vector", tiles: [`openalbedo://${worldId}/{z}/{x}/{y}`], minzoom: minZ, maxzoom: 14, attribution: credit });
        await addWorldLayers();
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
        if (lcIds.size) { removeLayers(lcIds); await addLandcoverLayers(); }
        if (overIds.size) { removeLayers(overIds); await addOverviewLayers(); }
        if (owned.size) { removeLayers(owned); await addWorldLayers(); }
        paintBackground();
        await refresh();
      },
      refresh,
      prepare,
      regions: () => regions.slice(),
      /* The squares of zooms up to this one come from the world overview. */
      get overviewZoom() { return minZ - 1; },
    };
  }

  function baseStyle(theme) {
    return {
      version: 8, glyphs: GLYPHS, sprite: SPRITE, sources: {},
      layers: [{ id: "background", type: "background", paint: { "background-color": LAND[theme] || LAND.light } }],
    };
  }

  function makeMap(options) {
    const o = Object.assign({ zoom: 2, center: [15, 22], theme: "light" }, options || {});
    const { theme, api, onStatus, ...mapOpts } = o;
    const map = new maplibregl.Map(Object.assign({ style: baseStyle(theme), attributionControl: { compact: true } }, mapOpts));
    map.openalbedo = attach(map, { theme, api, onStatus, overview: true });
    return map;
  }

  global.OpenAlbedoMaps = { map: makeMap, attach, file, version: VERSION, _joinTiles: joinTiles };
})(window);
