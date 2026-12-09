/* OpenAlbedo Maps directions: routes worked out on this device. Free, no key, no server.

   const roads = OpenAlbedoRouting.open("https://huggingface.co/datasets/openalbedo/openalbedo-world-map/resolve/main/openalbedo-roads-asia-india-eastern-zone.bin");
   const r = await roads.route({ lat: 20.2961, lon: 85.8245 }, { lat: 20.2445, lon: 85.8181 }, "car");
   // r.distance_m, r.duration_s, r.coordinates ([lon, lat] pairs), r.steps ([{ name, distance_m }])
   // r.instructions: [{ type, modifier, exit, name, text, distance_m, location }], one per turn:
   //   type depart | turn | continue | fork | roundabout | arrive; modifier left | slight left | sharp left |
   //   straight | uturn | ... ; distance_m is how far to go after it, up to the next one.

   Routes across region borders: join the files of the regions along the way. Each file may carry its
   region's outline cells (from /api/v1/map/regions), so a file is read only where the route is:
   const net = OpenAlbedoRouting.join([{ url, bounds, cells }, ...]);  // same route() as above
   const net = OpenAlbedoRouting.trip(index.regions, from, to);        // the files along the way
   Files meet at the junctions they share near the border (same coordinates in both).

   Each region has one road file on Hugging Face (scripts/build_road_graph.py), split into squares of
   0.25 degrees. Only the squares a route passes through are read, with HTTP range requests, and kept
   for the next route, so a city's routes work offline once it has been loaded. Away from both ends of
   a long route only the file's main-road layer is read (1-degree squares, main roads only), so a
   route of hundreds of kilometres reads a few MB instead of every street on the way. Modes: car,
   bicycle, foot. Road data © OpenStreetMap contributors (ODbL). */
(function (global) {
  "use strict";
  const MAGIC = "OAROADS1";
  const MODE = { car: 1, bicycle: 2, bike: 2, foot: 4, walk: 4 };
  const SPEED = { bicycle: 15, foot: 5 };  // km/h; cars use each road's own speed
  const MAX_CAR_KMH = 90;                    // for the A* estimate on short routes
  const LONG_CAR_KMH = 75;                   // on long routes: a slight overestimate keeps the search narrow
  const LONG_M = 30000;                      // routes longer than this keep to main roads in the middle
  const MAIN_CLASS = 3;                      // motorway, trunk, primary, secondary: the main-road layer
  const K = 4294967296;                      // node key = file number * K + node id in that file
  const NO_ROUTE = "No route found between these points.";
  const SNAP_M = 3000;                       // a point further than this from any road has none
  const SNAP_TRIES = 64;                     // cut-off islands tried before giving up
  const NONE = 0xffffffff;
  const ROUNDABOUT = 8;                      // flag in the modes byte (files built since 2026-12)

  const BUSY = [429, 503];                   // the file host is busy: wait and ask again
  const BUSY_WAIT_S = [1, 3];
  async function readRange(url, start, length) {
    let res;
    for (let i = 0; ; i++) {
      res = await fetch(url, { headers: { Range: `bytes=${start}-${start + length - 1}` } });
      if (!BUSY.includes(res.status) || i >= BUSY_WAIT_S.length) break;
      const after = Number(res.headers && res.headers.get && res.headers.get("Retry-After"));
      await new Promise(ok => setTimeout(ok, 1000 * Math.min(10, after > 0 ? after : BUSY_WAIT_S[i])));
    }
    if (!res.ok) throw new Error(`Road file not available (${res.status})`);
    const buf = await res.arrayBuffer();
    // A server that ignores Range sends the whole file.
    return res.status === 200 ? buf.slice(start, start + length) : buf;
  }
  async function gunzip(buf) {
    const stream = new Blob([buf]).stream().pipeThrough(new DecompressionStream("gzip"));
    return new Response(stream).arrayBuffer();
  }

  /* A square of the file. A far square (main-road layer) also has node ids and link end points. */
  function parseSquare(buf, far = false) {
    const [n, m, g, nb] = new Uint32Array(buf, 0, 4);
    let o = 16;
    const take = (Type, count) => { const a = new Type(buf, o, count); o += count * Type.BYTES_PER_ELEMENT; return a; };
    const s = { n, m, far };
    if (far) s.ids = take(Uint32Array, n);
    Object.assign(s, {
      lat: take(Int32Array, n), lon: take(Int32Array, n), firstEdge: take(Uint32Array, n + 1),
      to: take(Uint32Array, m), lengthDm: take(Uint32Array, m), name: take(Uint32Array, m),
      firstPoint: take(Uint32Array, m + 1), points: take(Int32Array, 2 * g),
    });
    if (far) { s.toLat = take(Int32Array, m); s.toLon = take(Int32Array, m); }
    Object.assign(s, { speed: take(Uint8Array, m), modes: take(Uint8Array, m), cls: take(Uint8Array, m) });
    s.names = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, o, nb)));
    if (far) { s.local = new Map(); for (let i = 0; i < n; i++) s.local.set(s.ids[i], i); }
    return s;
  }
  /* Node (as an id in its file) at exact micro-degree coordinates, if the square has one. */
  function nodeByCoord(s, lat6, lon6) {
    if (!s.byCoord) {
      s.byCoord = new Map();
      for (let i = 0; i < s.n; i++) s.byCoord.set(`${s.lat[i]}:${s.lon[i]}`, s.far ? s.ids[i] : s.first + i);
    }
    return s.byCoord.get(`${lat6}:${lon6}`);
  }
  /* The zoom-z map square of a point, as x * 2^z + y (as in the region index). */
  function webCell(lat, lon, z) {
    const n = 2 ** z, la = Math.max(-85, Math.min(85, lat)) * Math.PI / 180;
    const x = Math.min(n - 1, Math.floor((lon + 180) / 360 * n));
    const y = Math.min(n - 1, Math.floor((1 - Math.asinh(Math.tan(la)) / Math.PI) / 2 * n));
    return x * n + y;
  }

  function metres(lat1, lon1, lat2, lon2) {
    const r = Math.PI / 180, p1 = lat1 * r, p2 = lat2 * r;
    const a = Math.sin((p2 - p1) / 2) ** 2 + Math.cos(p1) * Math.cos(p2) * Math.sin((lon2 - lon1) * r / 2) ** 2;
    return 6371008.8 * 2 * Math.asin(Math.sqrt(Math.min(1, a)));
  }

  /* A small binary heap of [priority, node]. */
  class Heap {
    constructor() { this.a = []; }
    get size() { return this.a.length; }
    push(p, v) {
      const a = this.a; a.push([p, v]); let i = a.length - 1;
      while (i > 0) { const j = (i - 1) >> 1; if (a[j][0] <= a[i][0]) break; [a[i], a[j]] = [a[j], a[i]]; i = j; }
    }
    pop() {
      const a = this.a, top = a[0], last = a.pop();
      if (a.length) {
        a[0] = last; let i = 0;
        for (;;) {
          const l = 2 * i + 1, r = l + 1; let k = i;
          if (l < a.length && a[l][0] < a[k][0]) k = l;
          if (r < a.length && a[r][0] < a[k][0]) k = r;
          if (k === i) break; [a[i], a[k]] = [a[k], a[i]]; i = k;
        }
      }
      return top;
    }
  }

  /* Compass bearing in degrees from one [lon, lat] to another. */
  function bearing(p, q) {
    const r = Math.PI / 180, y = Math.sin((q[0] - p[0]) * r) * Math.cos(q[1] * r);
    const x = Math.cos(p[1] * r) * Math.sin(q[1] * r) - Math.sin(p[1] * r) * Math.cos(q[1] * r) * Math.cos((q[0] - p[0]) * r);
    return (Math.atan2(y, x) / r + 360) % 360;
  }
  /* Direction a line leaves its first point, taken some metres along so a kink at the junction
     does not decide it. */
  function leaving(pts, along = 20) {
    let d = 0;
    for (let k = 1; k < pts.length; k++) {
      d += metres(pts[k - 1][1], pts[k - 1][0], pts[k][1], pts[k][0]);
      if (d >= along || k === pts.length - 1) return bearing(pts[0], pts[k]);
    }
    return null;
  }
  const arriving = (pts, along) => { const r = pts.slice().reverse(), b = leaving(r, along); return b === null ? null : (b + 180) % 360; };
  const turnAngle = (inB, outB) => ((outB - inB + 540) % 360) - 180;   // + right, - left
  const COMPASS = ["north", "northeast", "east", "southeast", "south", "southwest", "west", "northwest"];
  const ORD = (n) => n + (n % 100 >= 11 && n % 100 <= 13 ? "th" : ["th", "st", "nd", "rd"][n % 10] || "th");

  function modifierOf(a) {
    const s = a < 0 ? "left" : "right", m = Math.abs(a);
    if (m < 30) return "straight";
    if (m < 60) return `slight ${s}`;
    if (m < 140) return s;
    if (m < 170) return `sharp ${s}`;
    return "uturn";
  }

  function textOf(i) {
    const onto = i.name ? ` onto ${i.name}` : "";
    switch (i.type) {
      case "depart": return `Head ${i.heading}${i.name ? ` on ${i.name}` : ""}`;
      case "arrive": return "Arrive at your destination";
      case "roundabout": return `At the roundabout, take the ${ORD(i.exit || 1)} exit${onto}`;
      case "fork": return `Keep ${i.modifier.replace("slight ", "")}${onto}`;
      case "continue": return i.name ? `Continue onto ${i.name}` : "Continue straight";
      default:
        if (i.modifier === "uturn") return `Make a U-turn${onto}`;
        if (i.modifier.startsWith("slight")) return `Bear ${i.modifier.slice(7)}${onto}`;
        if (i.modifier.startsWith("sharp")) return `Turn sharp ${i.modifier.slice(6)}${onto}`;
        return `Turn ${i.modifier}${onto}`;
    }
  }

  /* Turn-by-turn instructions from the legs of a route. Each leg: { pts ([lon, lat] from its start
     junction to its end junction), name, len, round, others } where `others` are the directions
     (bearings) of the other ways the traveller could take at the leg's start junction, without
     going back. A junction gets an instruction when the route does not simply go the straightest
     way, when the road name changes, and at roundabouts (with the number of the exit). */
  function instructionsFor(legs, end) {
    const out = [];
    if (!legs.length) return out;
    let cur = null, round = null, lastName = null;
    const push = (i) => { i.distance_m = 0; out.push(i); cur = i; return i; };
    legs.forEach((leg, k) => {
      const at = leg.pts[0];
      if (k === 0) {
        const b = leaving(leg.pts);
        push({ type: "depart", heading: COMPASS[Math.round((b || 0) / 45) % 8], modifier: "straight", name: leg.name, location: at });
        if (leg.round) round = push({ type: "roundabout", modifier: "right", exit: 0, name: null, location: at });
      } else {
        const prev = legs[k - 1];
        const inB = arriving(prev.pts), outB = leaving(leg.pts);
        const a = inB === null || outB === null ? 0 : turnAngle(inB, outB);
        const alts = leg.others.map((b) => (inB === null ? 0 : turnAngle(inB, b)));
        if (leg.round && !prev.round) {
          round = push({ type: "roundabout", modifier: a < 0 ? "left" : "right", exit: 0, name: null, location: at });
        } else if (leg.round && prev.round) {
          if (leg.others.length) round.exit++;           // an exit the route passes by
        } else if (!leg.round && prev.round) {
          if (round) { round.exit++; round.name = leg.name; }
          round = null;
        } else {
          const straightest = alts.every((x) => Math.abs(x) > Math.abs(a) + 10);
          const renamed = leg.name && leg.name !== lastName;
          const m = modifierOf(a);
          if (!straightest && alts.length && Math.abs(a) < 30) {
            // A fork: two ways ahead; say which side.
            const side = alts.some((x) => Math.abs(x) < 45 && x > a) ? "slight left" : "slight right";
            push({ type: "fork", modifier: side, name: leg.name, location: at });
          } else if (!straightest && alts.length) {
            push({ type: "turn", modifier: m, name: leg.name, location: at });
          } else if (renamed) {
            push(Math.abs(a) >= 30 ? { type: "turn", modifier: m, name: leg.name, location: at }
              : { type: "continue", modifier: "straight", name: leg.name, location: at });
          }
        }
      }
      if (leg.name) lastName = leg.name;
      cur.distance_m += leg.len;
    });
    push({ type: "arrive", modifier: "straight", name: null, location: end });
    // A name that lasts only a few metres (a named square, a bridge) is not worth saying, and
    // without it the road may simply go on under the name it had before.
    const kept = [out[0]];
    for (let k = 1; k < out.length; k++) {
      const i = out[k], last = kept[kept.length - 1];
      const brief = i.type === "continue" && i.distance_m < 30 && k < out.length - 1;
      const same = i.type === "continue" && i.name && i.name === last.name;
      if (brief || same) last.distance_m += i.distance_m; else kept.push(i);
    }
    out.length = 0; out.push(...kept);
    out.forEach((i) => { i.distance_m = Math.round(i.distance_m); if (i.type === "roundabout") i.exit = Math.max(1, i.exit); i.text = textOf(i); });
    return out;
  }

  class Roads {
    /* opts (all optional): bounds [w, s, e, n] and cells (zoom-`cellZoom` squares of the region's
       outline), used when this file is joined with others to tell where it has roads. */
    constructor(url, opts = {}) {
      this.url = url; this.squares = new Map(); this.loading = new Map(); this.index = null;
      this.bounds = opts.bounds || null; this.cells = opts.cells ? new Set(opts.cells) : null; this.cellZoom = opts.cellZoom || 7;
      this.minReach = 300;   // a node that reaches fewer nodes than this is on a road cut off from the rest
    }

    async ready() {
      if (this.index) return this.index;
      if (!this._indexP) {
        this._indexP = (async () => {
          const head = await readRange(this.url, 0, 12);
          if (new TextDecoder().decode(new Uint8Array(head, 0, 8)) !== MAGIC) throw new Error("Not an OpenAlbedo road file");
          const len = new DataView(head).getUint32(8, true);
          const idx = JSON.parse(new TextDecoder().decode(await readRange(this.url, 12, len)));
          // Squares in node-id order, to find the square of any node.
          idx.order = Object.entries(idx.cells).map(([k, c]) => ({ key: k, off: c[0], len: c[1], first: c[2], count: c[3] }))
            .sort((x, y) => x.first - y.first);
          this.index = idx;
          return idx;
        })();
        this._indexP.catch(() => { this._indexP = null; });
      }
      return this._indexP;
    }

    /* Whether this file may have roads at a point (before its index is read). */
    covers(lat, lon) {
      if (this.cells) return this.cells.has(webCell(lat, lon, this.cellZoom));
      const b = this.bounds || (this.index && this.index.bounds);
      return !b || (lon >= b[0] - 0.05 && lon <= b[2] + 0.05 && lat >= b[1] - 0.05 && lat <= b[3] + 0.05);
    }

    squareKeyAt(lat, lon) { const d = this.index.cell_deg; return `${Math.floor(lon / d)}_${Math.floor(lat / d)}`; }
    farKeyAt(lat, lon) { const d = this.index.far.cell_deg; return `f${Math.floor(lon / d)}_${Math.floor(lat / d)}`; }

    squareOfNode(id) {
      const o = this.index.order; let lo = 0, hi = o.length - 1;
      while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (o[mid].first <= id) lo = mid; else hi = mid - 1; }
      return o[lo];
    }

    /* A square by key; keys of the main-road layer start with "f". */
    async square(key) {
      if (this.squares.has(key)) return this.squares.get(key);
      if (!this.loading.has(key)) {
        const far = key[0] === "f";
        const c = far ? (this.index.far && this.index.far.cells[key.slice(1)]) : this.index.cells[key];
        if (!c) return null;
        this.loading.set(key, (async () => {
          const s = parseSquare(await gunzip(await readRange(this.url, c[0], c[1])), far);
          s.first = far ? 0 : c[2]; s.key = key;
          this.squares.set(key, s);
          return s;
        })());
      }
      return this.loading.get(key);
    }
    /* The square, or null when it cannot be read (no connection and not saved): the search then
       treats it as a dead end and finds a way through what it has. */
    async squareOrNull(key) {
      try { return await this.square(key); } catch (_) { this.loading.delete(key); return null; }
    }

    async nodeSquare(id) { return this.square(this.squareOfNode(id).key); }
    async nodeSquareOrNull(id) { return this.squareOrNull(this.squareOfNode(id).key); }

    /* The node of this file at exact coordinates (micro-degrees), in the full layer or the main-road layer. */
    async nodeAt(lat6, lon6) {
      await this.ready();
      const key = this.squareKeyAt(lat6 / 1e6, lon6 / 1e6);
      if (!this.index.cells[key]) return undefined;
      const s = await this.squareOrNull(key);
      return s ? nodeByCoord(s, lat6, lon6) : undefined;
    }
    async farNodeAt(lat6, lon6) {
      await this.ready();
      if (!this.index.far) return undefined;
      const s = await this.squareOrNull(this.farKeyAt(lat6 / 1e6, lon6 / 1e6));
      return s ? nodeByCoord(s, lat6, lon6) : undefined;
    }

    /* The nearest node to a point with a road the mode may use, from which `reach` (modes) leads on. */
    async snap(lat, lon, bit, reach = bit) {
      await this.ready();
      const d = this.index.cell_deg;
      const ix = Math.floor(lon / d), iy = Math.floor(lat / d);
      // Neighbouring squares only when the point is within about 2 km of an edge.
      const near = 0.02, fx = lon / d - ix, fy = lat / d - iy, m = near / d;
      const xs = [0].concat(fx < m ? [-1] : [], fx > 1 - m ? [1] : []);
      const ys = [0].concat(fy < m ? [-1] : [], fy > 1 - m ? [1] : []);
      const nearest = [];                   // usable nodes within SNAP_M, nearest first
      for (const dx of xs) for (const dy of ys) {
        const s = await this.squareOrNull(`${ix + dx}_${iy + dy}`);
        if (!s) continue;
        for (let i = 0; i < s.n; i++) {
          const dist = metres(lat, lon, s.lat[i] / 1e6, s.lon[i] / 1e6);
          if (dist > SNAP_M) continue;
          let ok = false;
          for (let e = s.firstEdge[i]; e < s.firstEdge[i + 1]; e++) if (s.modes[e] & bit) { ok = true; break; }
          if (ok) nearest.push({ id: s.first + i, dist, lat: s.lat[i] / 1e6, lon: s.lon[i] / 1e6 });
        }
      }
      nearest.sort((p, q) => p.dist - q.dist);
      // Skip roads cut off from the rest (a closed compound, a broken bit of map, the service roads
      // of a closed airport): the nearest node that leads somewhere wins. A node of an island
      // already found is not tried again, so a large compound costs one look.
      const islands = new Set();
      let tries = 0;
      for (const c of nearest) {
        if (islands.has(c.id)) continue;
        const cut = await this.island(c.id, this.minReach, reach);
        if (!cut) return c;
        cut.forEach((v) => islands.add(v));
        if (++tries >= SNAP_TRIES) break;
      }
      return nearest[0] || null;
    }

    /* True when at least `enough` nodes can be reached from this one by the given modes (any
       by default). */
    async leadsSomewhere(start, enough = this.minReach, bit = 0xff) { return !(await this.island(start, enough, bit)); }

    /* The nodes reachable from start when they are fewer than `enough` (a road cut off from the
       rest), else null. */
    async island(start, enough = this.minReach, bit = 0xff) {
      const seen = new Set([start]), todo = [start];
      while (todo.length) {
        const u = todo.pop();
        const s = await this.nodeSquareOrNull(u);
        if (!s) return null;                  // runs into a square not loaded: assume it goes on
        const i = u - s.first;
        for (let e = s.firstEdge[i]; e < s.firstEdge[i + 1]; e++) {
          if (!(s.modes[e] & bit) || seen.has(s.to[e])) continue;
          seen.add(s.to[e]); todo.push(s.to[e]);
          if (seen.size >= enough) return null;
        }
      }
      return seen;
    }

    /* Where link e of square s ends, as [lon, lat], or null when that square cannot be read. */
    async linkEnd(s, e) {
      if (s.far) return [s.toLon[e] / 1e6, s.toLat[e] / 1e6];
      const vs = await this.nodeSquareOrNull(s.to[e]);
      return vs ? [vs.lon[s.to[e] - vs.first] / 1e6, vs.lat[s.to[e] - vs.first] / 1e6] : null;
    }

    /* Directions of the ways out of node i of square s that the mode may take, other than link
       `taken` and the way back to node `came`. */
    async otherWays(s, i, taken, came, bit) {
      const out = [], at = [s.lon[i] / 1e6, s.lat[i] / 1e6];
      for (let e = s.firstEdge[i]; e < s.firstEdge[i + 1]; e++) {
        if (e === taken || !(s.modes[e] & bit) || s.to[e] === came) continue;
        const pts = [at];
        for (let k = s.firstPoint[e]; k < s.firstPoint[e + 1]; k++) pts.push([s.points[2 * k + 1] / 1e6, s.points[2 * k] / 1e6]);
        const end = await this.linkEnd(s, e);
        if (end) pts.push(end);
        const b = pts.length > 1 ? leaving(pts) : null;
        if (b !== null) out.push(b);
      }
      return out;
    }

    /* A route between two points: { distance_m, duration_s, coordinates, steps, instructions } or throws. */
    route(from, to, mode = "car", opts = {}) { return new Network([this]).route(from, to, mode, opts); }
  }

  /* One or more road files searched as one network. */
  class Network {
    constructor(files) { this.files = files; }

    /* The nearest usable node among the files that have roads at the point. */
    async snap(p, bit, reach) {
      let best = null;
      for (let f = 0; f < this.files.length; f++) {
        const F = this.files[f];
        if (this.files.length > 1 && !F.covers(p.lat, p.lon)) continue;
        let c = null;
        try { c = await F.snap(p.lat, p.lon, bit, reach); } catch (e) { if (this.files.length === 1) throw e; }
        if (c && (!best || c.dist < best.dist)) best = { ...c, f };
      }
      return best;
    }

    async route(from, to, mode = "car", opts = {}) {
      const bit = MODE[mode];
      if (!bit) throw new Error(`Unknown mode ${mode}`);
      // The start must lead on by this mode; the end only by any (one-way streets lead into it).
      const a = await this.snap(from, bit, bit), b = await this.snap(to, bit, 0xff);
      if (!a || !b) throw new Error("No road near one of the points.");
      const straight = metres(a.lat, a.lon, b.lat, b.lon);
      const useFar = opts.far !== false && straight > LONG_M;
      try { return await this.search(a, b, mode, bit, useFar, straight, opts); } catch (e) {
        // Main roads alone may not get there (an island of small roads): try every street.
        if (!useFar || e.message !== NO_ROUTE) throw e;
        return this.search(a, b, mode, bit, false, straight, opts);
      }
    }

    /* The links out of node id of file f at c ([lat, lon]): every street, or with `main` only main
       roads (from the main-road layer where the file has it), and the same junction in other files. */
    async linksOf(f, id, c, main, bit) {
      const F = this.files[f], out = [];
      let s = null, i = -1;
      const far = main && F.index.far;
      if (far) {
        const fs = await F.squareOrNull(F.farKeyAt(c[0], c[1]));
        if (fs && fs.local.has(id)) { s = fs; i = fs.local.get(id); }
      }
      if (!s) { s = await F.nodeSquareOrNull(id); if (s) i = id - s.first; }
      if (s) {
        const maxCls = main ? MAIN_CLASS : 255;
        for (let e = s.firstEdge[i]; e < s.firstEdge[i + 1]; e++) {
          if ((s.modes[e] & bit) && s.cls[e] <= maxCls) out.push({ f, s, e, v: f * K + s.to[e] });
        }
      }
      if (this.files.length > 1) {
        const lat6 = Math.round(c[0] * 1e6), lon6 = Math.round(c[1] * 1e6), deadEnd = out.length <= 1;
        for (let h = 0; h < this.files.length; h++) {
          const H = this.files[h];
          if (h === f || !H.covers(c[0], c[1])) continue;
          let other;
          try {
            await H.ready();
            if (main && H.index.far) other = await H.farNodeAt(lat6, lon6);
            // The full layer of the other file: near the ends, or where this file's roads stop.
            if (other === undefined && (!main || deadEnd || !H.index.far)) other = await H.nodeAt(lat6, lon6);
          } catch (_) { continue; }
          if (other !== undefined) out.push({ x: true, v: h * K + other });
        }
      }
      return out;
    }

    async search(a, b, mode, bit, useFar, straight, opts) {
      const maxVisits = opts.maxVisits || 2_000_000;
      const fixed = SPEED[mode === "walk" ? "foot" : mode === "bike" ? "bicycle" : mode];
      const kmh = (s, e) => (bit === 1 ? s.speed[e] : fixed);
      const fastest = (bit === 1 ? (straight > 50000 ? LONG_CAR_KMH : MAX_CAR_KMH) : fixed) / 3.6;
      const A = a.f * K + a.id, B = b.f * K + b.id;
      const g = new Map([[A, 0]]);
      const prev = new Map();            // node -> link that reached it: { u, f, s, e } or { u, x } between files
      // A long route keeps to main roads once it has reached one, except near either end: the
      // middle of the trip reads only the main-road layer. A start far from any main road still
      // gets there on small roads, because a path that has not met a main road may use any.
      const onMain = new Map([[A, false]]);
      const nearM = Math.min(8000, Math.max(4000, 0.03 * straight));
      const done = new Set();
      const heap = new Heap();
      const coord = new Map([[A, [a.lat, a.lon]], [B, [b.lat, b.lon]]]);
      heap.push(straight / fastest, A);
      let visits = 0;
      while (heap.size) {
        const [, u] = heap.pop();
        if (done.has(u)) continue;
        if (u === B) break;
        done.add(u);
        if (++visits > maxVisits) throw new Error("This route is too long to work out on this device yet.");
        if (opts.deadline && (visits & 1023) === 0 && Date.now() > opts.deadline) throw new Error("This route took too long to work out.");
        const c = coord.get(u), f = Math.floor(u / K);
        const main = useFar && onMain.get(u) && metres(c[0], c[1], a.lat, a.lon) > nearM && metres(c[0], c[1], b.lat, b.lon) > nearM;
        for (const l of await this.linksOf(f, u - f * K, c, main, bit)) {
          const v = l.v;
          if (done.has(v)) continue;
          const cost = g.get(u) + (l.x ? 0 : (l.s.lengthDm[l.e] / 10) / (kmh(l.s, l.e) / 3.6));
          if (cost >= (g.has(v) ? g.get(v) : Infinity)) continue;
          let cv = coord.get(v);
          if (!cv) {
            if (l.x) cv = c;
            else { const end = await this.files[f].linkEnd(l.s, l.e); if (!end) continue; cv = [end[1], end[0]]; }
            coord.set(v, cv);
          }
          g.set(v, cost);
          prev.set(v, { ...l, u });
          onMain.set(v, onMain.get(u) || (!l.x && (l.s.far || l.s.cls[l.e] <= MAIN_CLASS)));
          heap.push(cost + metres(cv[0], cv[1], b.lat, b.lon) / fastest, v);
        }
      }
      if (!g.has(B)) throw new Error(NO_ROUTE);

      // Walk back from the end, collecting the road line, the names and the turns along it.
      const legs = [];
      for (let v = B; v !== A;) { const p = prev.get(v); legs.push([v, p]); v = p.u; }
      legs.reverse();
      const coords = [[a.lon, a.lat]];
      const steps = [], turns = [];
      let distance = 0;
      for (const [v, p] of legs) {
        if (p.x) continue;                  // from one region file to the next, at the same junction
        const { s, e, f, u } = p, F = this.files[f], id = u - f * K;
        const cu = coord.get(u), cv = coord.get(v);
        const pts = [[cu[1], cu[0]]];
        for (let k = s.firstPoint[e]; k < s.firstPoint[e + 1]; k++) pts.push([s.points[2 * k + 1] / 1e6, s.points[2 * k] / 1e6]);
        pts.push([cv[1], cv[0]]);
        coords.push(...pts.slice(1));
        const len = s.lengthDm[e] / 10;
        distance += len;
        const name = s.name[e] === NONE ? null : s.names[s.name[e]];
        const last = steps[steps.length - 1];
        if (last && last.name === name) last.distance_m += len; else steps.push({ name, distance_m: len });
        const before = prev.get(u), came = before && !before.x && before.f === f ? before.u - f * K : -1;
        const ui = s.far ? s.local.get(id) : id - s.first;
        turns.push({ pts, name, len, round: !!(s.modes[e] & ROUNDABOUT), others: await F.otherWays(s, ui, e, came, bit) });
      }
      steps.forEach((st) => { st.distance_m = Math.round(st.distance_m); });
      const instructions = instructionsFor(turns, [b.lon, b.lat]);
      return {
        mode, distance_m: Math.round(distance), duration_s: Math.round(g.get(B)),
        coordinates: coords, steps, instructions, from: [a.lon, a.lat], to: [b.lon, b.lat],
        files: [...new Set(legs.filter(([, p]) => !p.x).map(([, p]) => this.files[p.f].url))],
        credit: "© OpenStreetMap contributors",
      };
    }
  }

  const open = (url, opts) => new Roads(url, opts);
  /* Files of neighbouring regions as one network: Roads objects or { url, bounds, cells, cellZoom }. */
  const join = (files) => new Network(files.map((x) => (x instanceof Roads ? x : new Roads(x.url, x))));

  /* The network for a trip from the region index (/api/v1/map/regions): every region with roads
     along the way, joined. The way is the straight line between the points and a band on both
     sides a quarter of the trip wide (20 to 150 km), as zoom-`cellZoom` squares of the region
     outlines (regions without an outline: by their box). Null when no road file covers an end.
     `cache` (a Map, url -> file) keeps files and what was read of them from trip to trip. */
  function trip(regions, from, to, { cache = new Map(), cellZoom = 7 } = {}) {
    const R = 6371008.8, rad = Math.PI / 180, midLat = ((from.lat + to.lat) / 2) * rad;
    const dx = (to.lon - from.lon) * rad * Math.cos(midLat) * R, dy = (to.lat - from.lat) * rad * R;
    const len = Math.hypot(dx, dy) || 1, w = Math.min(150e3, Math.max(20e3, len / 4));
    const nx = -dy / len, ny = dx / len, steps = Math.max(2, Math.ceil(len / 20e3));
    const cells = new Set(), pts = [];
    for (let i = 0; i <= steps; i++) {
      const t = i / steps, lat = from.lat + t * (to.lat - from.lat), lon = from.lon + t * (to.lon - from.lon);
      for (const k of [-1, -0.5, 0, 0.5, 1]) {
        const la = lat + (k * w * ny) / (R * rad), lo = lon + (k * w * nx) / (R * rad * Math.max(0.05, Math.cos(la * rad)));
        pts.push([la, lo]); cells.add(webCell(la, lo, cellZoom));
      }
    }
    const files = regions.filter((r) => r.roads_url && (r.cells ? r.cells.some((c) => cells.has(c))
      : pts.some(([la, lo]) => lo >= r.bounds[0] && lo <= r.bounds[2] && la >= r.bounds[1] && la <= r.bounds[3])))
      .map((r) => {
        if (!cache.has(r.roads_url)) cache.set(r.roads_url, new Roads(r.roads_url, { bounds: r.bounds, cells: r.cells, cellZoom }));
        return cache.get(r.roads_url);
      });
    if (!files.some((f) => f.covers(from.lat, from.lon)) || !files.some((f) => f.covers(to.lat, to.lon))) return null;
    return new Network(files);
  }
  global.OpenAlbedoRouting = { open, join, trip, version: "1.2.1" };
})(typeof window !== "undefined" ? window : globalThis);
