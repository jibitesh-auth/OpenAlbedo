/* OpenAlbedo Maps directions: routes worked out on this device. Free, no key, no server.

   const roads = OpenAlbedoRouting.open("https://huggingface.co/datasets/openalbedo/openalbedo-world-map/resolve/main/openalbedo-roads-asia-india-eastern-zone.bin");
   const r = await roads.route({ lat: 20.2961, lon: 85.8245 }, { lat: 20.2445, lon: 85.8181 }, "car");
   // r.distance_m, r.duration_s, r.coordinates ([lon, lat] pairs), r.steps ([{ name, distance_m }])

   Each region has one road file on Hugging Face (scripts/build_road_graph.py), split into squares of
   0.25 degrees. Only the squares a route passes through are read, with HTTP range requests, and kept
   for the next route, so a city's routes work offline once it has been loaded. Modes: car, bicycle,
   foot. Road data © OpenStreetMap contributors (ODbL). */
(function (global) {
  "use strict";
  const MAGIC = "OAROADS1";
  const MODE = { car: 1, bicycle: 2, bike: 2, foot: 4, walk: 4 };
  const SPEED = { bicycle: 15, foot: 5 };  // km/h; cars use each road's own speed
  const MAX_CAR_KMH = 90;                    // for the A* estimate: no road is faster
  const NONE = 0xffffffff;

  async function readRange(url, start, length) {
    const res = await fetch(url, { headers: { Range: `bytes=${start}-${start + length - 1}` } });
    if (!res.ok) throw new Error(`Road file not available (${res.status})`);
    const buf = await res.arrayBuffer();
    // A server that ignores Range sends the whole file.
    return res.status === 200 ? buf.slice(start, start + length) : buf;
  }
  async function gunzip(buf) {
    const stream = new Blob([buf]).stream().pipeThrough(new DecompressionStream("gzip"));
    return new Response(stream).arrayBuffer();
  }

  function parseSquare(buf) {
    const h = new Uint32Array(buf, 0, 4);
    const [n, m, g, nb] = h;
    let o = 16;
    const take = (Type, count) => { const a = new Type(buf, o, count); o += count * Type.BYTES_PER_ELEMENT; return a; };
    const s = {
      n, m,
      lat: take(Int32Array, n), lon: take(Int32Array, n), firstEdge: take(Uint32Array, n + 1),
      to: take(Uint32Array, m), lengthDm: take(Uint32Array, m), name: take(Uint32Array, m),
      firstPoint: take(Uint32Array, m + 1), points: take(Int32Array, 2 * g),
      speed: take(Uint8Array, m), modes: take(Uint8Array, m), cls: take(Uint8Array, m),
    };
    s.names = JSON.parse(new TextDecoder().decode(new Uint8Array(buf, o, nb)));
    return s;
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

  class Roads {
    constructor(url) {
      this.url = url; this.squares = new Map(); this.loading = new Map(); this.index = null;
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
      }
      return this._indexP;
    }

    squareKeyAt(lat, lon) { const d = this.index.cell_deg; return `${Math.floor(lon / d)}_${Math.floor(lat / d)}`; }

    squareOfNode(id) {
      const o = this.index.order; let lo = 0, hi = o.length - 1;
      while (lo < hi) { const mid = (lo + hi + 1) >> 1; if (o[mid].first <= id) lo = mid; else hi = mid - 1; }
      return o[lo];
    }

    async square(key) {
      if (this.squares.has(key)) return this.squares.get(key);
      if (!this.loading.has(key)) {
        const c = this.index.cells[key];
        if (!c) return null;
        this.loading.set(key, (async () => {
          const s = parseSquare(await gunzip(await readRange(this.url, c[0], c[1])));
          s.first = c[2]; s.key = key;
          this.squares.set(key, s);
          return s;
        })());
      }
      return this.loading.get(key);
    }

    async nodeSquare(id) { return this.square(this.squareOfNode(id).key); }

    /* The node's square, or null when it cannot be read (no connection and not saved): the
       search then treats that square as a dead end and finds a way through what it has. */
    async nodeSquareOrNull(id) {
      try { return await this.nodeSquare(id); } catch (_) { this.loading.delete(this.squareOfNode(id).key); return null; }
    }

    /* The nearest node to a point with a road the mode may use. */
    async snap(lat, lon, bit) {
      await this.ready();
      const d = this.index.cell_deg;
      const ix = Math.floor(lon / d), iy = Math.floor(lat / d);
      // Neighbouring squares only when the point is within about 2 km of an edge.
      const near = 0.02, fx = lon / d - ix, fy = lat / d - iy, m = near / d;
      const xs = [0].concat(fx < m ? [-1] : [], fx > 1 - m ? [1] : []);
      const ys = [0].concat(fy < m ? [-1] : [], fy > 1 - m ? [1] : []);
      const near8 = [];                     // the 8 nearest usable nodes, nearest first
      for (const dx of xs) for (const dy of ys) {
        let s = null;
        try { s = await this.square(`${ix + dx}_${iy + dy}`); } catch (_) { this.loading.delete(`${ix + dx}_${iy + dy}`); }
        if (!s) continue;
        for (let i = 0; i < s.n; i++) {
          let ok = false;
          for (let e = s.firstEdge[i]; e < s.firstEdge[i + 1]; e++) if (s.modes[e] & bit) { ok = true; break; }
          if (!ok) continue;
          const dist = metres(lat, lon, s.lat[i] / 1e6, s.lon[i] / 1e6);
          if (near8.length === 8 && dist >= near8[7].dist) continue;
          near8.push({ id: s.first + i, dist, lat: s.lat[i] / 1e6, lon: s.lon[i] / 1e6 });
          near8.sort((p, q) => p.dist - q.dist);
          if (near8.length > 8) near8.pop();
        }
      }
      // Skip a road cut off from the rest (a closed compound, a broken bit of map): the nearest
      // node that leads somewhere wins.
      for (const c of near8) if (await this.leadsSomewhere(c.id)) return c;
      return near8[0] || null;
    }

    /* True when at least `enough` nodes can be reached from this one by any way of travel. Any
       mode, so that the far end of a one-way street does not look cut off: a closed compound is
       cut off for everyone. */
    async leadsSomewhere(start, enough = this.minReach) {
      const seen = new Set([start]), todo = [start];
      while (todo.length) {
        const u = todo.pop();
        const s = await this.nodeSquareOrNull(u);
        if (!s) return true;                  // runs into a square not loaded: assume it goes on
        const i = u - s.first;
        for (let e = s.firstEdge[i]; e < s.firstEdge[i + 1]; e++) {
          if (!s.modes[e] || seen.has(s.to[e])) continue;
          seen.add(s.to[e]); todo.push(s.to[e]);
          if (seen.size >= enough) return true;
        }
      }
      return false;
    }

    /* A route between two points: { distance_m, duration_s, coordinates, steps } or throws. */
    async route(from, to, mode = "car", opts = {}) {
      const bit = MODE[mode];
      if (!bit) throw new Error(`Unknown mode ${mode}`);
      await this.ready();
      const a = await this.snap(from.lat, from.lon, bit), b = await this.snap(to.lat, to.lon, bit);
      if (!a || !b) throw new Error("No road near one of the points.");
      const maxVisits = opts.maxVisits || 2_000_000;
      const kmh = (s, e) => (bit === 1 ? s.speed[e] : SPEED[mode === "walk" ? "foot" : mode === "bike" ? "bicycle" : mode]);
      const fastest = (bit === 1 ? MAX_CAR_KMH : SPEED[mode === "walk" ? "foot" : mode === "bike" ? "bicycle" : mode]) / 3.6;
      const g = new Map([[a.id, 0]]);
      const prev = new Map();            // node -> [from node, square key, edge index]
      const done = new Set();
      const heap = new Heap();
      heap.push(metres(a.lat, a.lon, b.lat, b.lon) / fastest, a.id);
      const coord = new Map([[a.id, [a.lat, a.lon]]]);
      let visits = 0;
      while (heap.size) {
        const [, u] = heap.pop();
        if (done.has(u)) continue;
        if (u === b.id) break;
        done.add(u);
        if (++visits > maxVisits) throw new Error("This route is too long to work out on this device yet.");
        const s = await this.nodeSquareOrNull(u);
        if (!s) continue;
        const i = u - s.first;
        for (let e = s.firstEdge[i]; e < s.firstEdge[i + 1]; e++) {
          if (!(s.modes[e] & bit)) continue;
          const v = s.to[e];
          if (done.has(v)) continue;
          const cost = g.get(u) + (s.lengthDm[e] / 10) / (kmh(s, e) / 3.6);
          if (cost >= (g.has(v) ? g.get(v) : Infinity)) continue;
          g.set(v, cost);
          prev.set(v, [u, s.key, e]);
          let c = coord.get(v);
          if (!c) {
            const vs = await this.nodeSquareOrNull(v);
            if (!vs) continue;
            c = [vs.lat[v - vs.first] / 1e6, vs.lon[v - vs.first] / 1e6];
            coord.set(v, c);
          }
          heap.push(cost + metres(c[0], c[1], b.lat, b.lon) / fastest, v);
        }
      }
      if (!g.has(b.id)) throw new Error("No route found between these points.");

      // Walk back from the end, collecting the road line and the names along it.
      const legs = [];
      for (let v = b.id; v !== a.id;) { const p = prev.get(v); legs.push(p); v = p[0]; }
      legs.reverse();
      const coords = [[a.lon, a.lat]];
      const steps = [];
      let distance = 0;
      for (const [u, key, e] of legs) {
        const s = this.squares.get(key);
        for (let k = s.firstPoint[e]; k < s.firstPoint[e + 1]; k++) coords.push([s.points[2 * k + 1] / 1e6, s.points[2 * k] / 1e6]);
        const vs = await this.nodeSquare(s.to[e]);
        const vi = s.to[e] - vs.first;
        coords.push([vs.lon[vi] / 1e6, vs.lat[vi] / 1e6]);
        const len = s.lengthDm[e] / 10;
        distance += len;
        const name = s.name[e] === NONE ? null : s.names[s.name[e]];
        const last = steps[steps.length - 1];
        if (last && last.name === name) last.distance_m += len; else steps.push({ name, distance_m: len });
      }
      steps.forEach((st) => { st.distance_m = Math.round(st.distance_m); });
      return {
        mode, distance_m: Math.round(distance), duration_s: Math.round(g.get(b.id)),
        coordinates: coords, steps, from: [a.lon, a.lat], to: [b.lon, b.lat],
        credit: "© OpenStreetMap contributors",
      };
    }
  }

  const open = (url) => new Roads(url);
  global.OpenAlbedoRouting = { open, version: "1.0.0" };
})(typeof window !== "undefined" ? window : globalThis);
