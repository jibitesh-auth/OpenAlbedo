/* Runs the browser router (openalbedo-routing.js) on the trips of the routing test, the same way the
   maps page does: the region files along the way, read by range requests, nothing cached between
   trips. Called by routing.py:

     node route_runner.js <openalbedo-routing.js> <input.json>

   input.json: { regions: [...from /api/v1/map/regions], trips: [{ id, from: {lat, lon}, to: {lat, lon}, mode }],
                 timeout_s }. A road file path that is not http(s) is read from disk (tests).
   Prints one JSON line per trip: { id, found, distance_m, duration_s, ms, bytes, files, error }. */
"use strict";
const fs = require("fs");

const realFetch = globalThis.fetch;
let bytes = 0, waited = 0;
// The test reads hundreds of files in a row from one machine, far more than one person does, and the
// file host answers 429 (too many requests) to that. With the dataset token it allows more; when it
// is still busy the runner waits and asks again, and the waiting is not counted in the trip's time.
const token = process.env.HF_TOKEN;
const sleep = ms => new Promise(ok => setTimeout(ok, ms));
globalThis.fetch = async (url, opts) => {
  if (/^https?:/.test(url)) {
    const headers = Object.assign({}, opts && opts.headers);
    if (token && /^https:\/\/huggingface\.co\//.test(url)) headers.Authorization = `Bearer ${token}`;
    let res;
    for (let i = 0; i < 8; i++) {
      res = await realFetch(url, Object.assign({}, opts, { headers }));
      if (res.status !== 429 && res.status !== 503) break;
      await res.arrayBuffer();
      const after = Number(res.headers.get("Retry-After"));
      const ms = 1000 * Math.min(60, after > 0 ? after : 2 ** i);
      waited += ms;
      await sleep(ms);
    }
    const buf = await res.arrayBuffer();
    bytes += buf.byteLength;
    return new Response(buf, { status: res.status, headers: res.headers });
  }
  const m = /bytes=(\d+)-(\d+)/.exec(opts.headers.Range);
  const fd = fs.openSync(url, "r");
  try {
    const n = +m[2] - +m[1] + 1, b = Buffer.alloc(n), got = fs.readSync(fd, b, 0, n, +m[1]);
    bytes += got;
    return new Response(b.subarray(0, got), { status: 206 });
  } finally { fs.closeSync(fd); }
};

require(process.argv[2]);
const input = JSON.parse(fs.readFileSync(process.argv[3], "utf-8"));

const withTimeout = (p, s) => Promise.race([p, new Promise((_, no) => setTimeout(() => no(new Error(`No answer within ${s} s.`)), s * 1000))]);

(async () => {
  for (const t of input.trips) {
    bytes = 0; waited = 0;
    const started = Date.now();
    const row = { id: t.id, found: false };
    try {
      const net = OpenAlbedoRouting.trip(input.regions, t.from, t.to);
      if (!net) throw new Error("No road file covers one of the ends.");
      const limit = input.timeout_s || 180;
      const r = await withTimeout(net.route(t.from, t.to, t.mode || "car", { deadline: started + limit * 1000 }), limit + 30);
      Object.assign(row, { found: true, distance_m: r.distance_m, duration_s: r.duration_s, files: r.files.length,
                           turns: r.instructions.length });
    } catch (e) {
      row.error = e.message;
    }
    row.ms = Date.now() - started - waited;
    row.waited_ms = waited;
    row.bytes = bytes;
    process.stdout.write(JSON.stringify(row) + "\n");
  }
  process.exit(0);   // a trip that timed out may still be reading
})();
