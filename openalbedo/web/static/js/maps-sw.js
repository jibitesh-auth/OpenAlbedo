/* OpenAlbedo Maps offline: keeps what the map page has read so it still works without a connection.

   Served at /maps-sw.js for the /maps page. Map files (.pmtiles) and road files (.bin) are read by
   byte range; each range is kept under its own key, because the Cache API cannot store a 206
   answer; a piece read at Hugging Face's CDN address is kept under the file's name, so it is found
   again whichever address reads it next. Everything is network first: with a connection you always get today's map, and without
   one you get the last copy. "Save offline" on the page reads every tile of the view, which passes
   through here and is kept. Old pieces are dropped once there are more than MAX_PIECES.
   Installed as an app (maps.webmanifest), the page and its files are kept at install, and a
   start screen (maps-offline.html) shows when it is opened offline before any page was kept. */
const MAP_CACHE = "openalbedo-map-v1";
const PAGE_CACHE = "openalbedo-page-v1";
const MAX_PIECES = 6000;

// The address Hugging Face redirects a map file to (its CDN) names the file only in this parameter.
const cdnFileName = (url) => {
  const m = /filename="([^"]+\.(?:pmtiles|bin))"/.exec(url.searchParams.get("response-content-disposition") || "");
  return m ? m[1] : null;
};
const isMapFile = (url) => (/\.(pmtiles|bin)$/.test(url.pathname) &&
  (url.pathname.includes("/tiles/") || url.pathname.includes("openalbedo-world-map"))) ||
  (url.hostname.endsWith(".hf.co") && Boolean(cdnFileName(url)));
// One key per file and range, whether it was read at huggingface.co or at the CDN address.
const pieceKey = (url, range) => {
  const name = url.hostname.endsWith(".hf.co") ? cdnFileName(url)
    : url.hostname === "huggingface.co" ? url.pathname.split("/").pop() : null;
  const file = name ? `https://openalbedo-map-file/${name}` : `${url.origin}${url.pathname}`;
  return `${file}?openalbedo-range=${encodeURIComponent(range)}`;
};
const isPage = (url) => (url.origin === self.location.origin &&
  (url.pathname === "/maps" || url.pathname.startsWith("/static/") || url.pathname === "/favicon.ico" ||
   /^\/api\/v1\/map\/(regions|layers|regions\/at)$/.test(url.pathname))) ||
  ["unpkg.com", "tiles.openfreemap.org"].includes(url.hostname);

const OFFLINE_PAGE = "/static/maps-offline.html";
const APP_SHELL = [OFFLINE_PAGE, "/maps.webmanifest", "/static/img/app/maps-192.png", "/static/img/app/maps-512.png"];

/* On install, keep the map page and every file it loads, so the installed app opens without a
   connection from the first time on (the first visit itself runs before this helper looks after
   it). A file that cannot be read now is simply left out: it is kept the next time it is read. */
async function keepAppShell() {
  const cache = await caches.open(PAGE_CACHE);
  await Promise.all(APP_SHELL.map((u) => cache.add(u).catch(() => {})));
  try {
    const res = await fetch("/maps");
    if (!res.ok) return;
    await cache.put("/maps", res.clone());
    const html = await res.text();
    const urls = new Set();
    for (const m of html.matchAll(/<(?:script|link|img)\s(?:[^>]*?\s)?(?:src|href)="([^"]+)"/g)) {
      const u = new URL(m[1].replace(/&amp;/g, "&"), self.location.origin);
      if (u.pathname.startsWith("/static/") && u.origin === self.location.origin) urls.add(u.href);
      else if (u.hostname === "unpkg.com") urls.add(u.href);
    }
    await Promise.all([...urls].map(async (u) => {
      try {
        const r = await fetch(u, new URL(u).origin === self.location.origin ? {} : { mode: "cors" });
        if (r.ok) await cache.put(u, r);
      } catch (_) { /* kept on its next read */ }
    }));
  } catch (_) { /* offline at install: the page is kept on its next read */ }
}

self.addEventListener("install", (e) => e.waitUntil(keepAppShell().finally(() => self.skipWaiting())));
self.addEventListener("activate", (e) => e.waitUntil(self.clients.claim()));

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (isMapFile(url)) event.respondWith(mapPiece(req, url));
  else if (url.origin === self.location.origin && url.pathname.startsWith("/api/v1/map/file-index/")) event.respondWith(indexPiece(req));
  else if (isPage(url)) event.respondWith(page(req));
});

async function page(req) {
  const cache = await caches.open(PAGE_CACHE);
  try {
    const res = await fetch(req);
    if (res.ok && res.type !== "opaque") cache.put(req, res.clone());
    return res;
  } catch (err) {
    const path = new URL(req.url).pathname;
    // Static files by name; "which region is here" from any saved answer, as only saved areas work offline.
    const hit = (await cache.match(req)) ||
      ((path.startsWith("/static/") || path === "/api/v1/map/regions/at" || path === "/maps") && await cache.match(req, { ignoreSearch: true }));
    if (hit) return hit;
    // Opening the app with no connection and no saved page: a start screen instead of the browser's error.
    if (req.mode === "navigate") {
      const offline = await cache.match(OFFLINE_PAGE);
      if (offline) return offline;
    }
    throw err;
  }
}

async function mapPiece(req, url) {
  const range = req.headers.get("Range");
  if (!range) return fetch(req);
  const key = pieceKey(url, range);
  // Pieces saved before keys were per file name (huggingface.co address).
  const oldKey = `${url.origin}${url.pathname}?openalbedo-range=${encodeURIComponent(range)}`;
  const cache = await caches.open(MAP_CACHE);
  try {
    const res = await fetch(req);
    if (res.status === 206) {
      const body = await res.clone().arrayBuffer();
      const headers = new Headers({ "Content-Type": res.headers.get("Content-Type") || "application/octet-stream",
                                    "X-Content-Range": res.headers.get("Content-Range") || "" });
      const etag = res.headers.get("ETag");
      if (etag) headers.set("X-ETag", etag);
      await cache.put(key, new Response(body, { status: 200, headers }));
      trim(cache);
    }
    return res;
  } catch (err) {
    const hit = (await cache.match(key)) || (oldKey !== key && await cache.match(oldKey));
    if (!hit) throw err;
    const body = await hit.arrayBuffer();
    const headers = new Headers({ "Content-Type": hit.headers.get("Content-Type"), "Content-Length": String(body.byteLength) });
    if (hit.headers.get("X-Content-Range")) headers.set("Content-Range", hit.headers.get("X-Content-Range"));
    if (hit.headers.get("X-ETag")) headers.set("ETag", hit.headers.get("X-ETag"));
    return new Response(body, { status: 206, headers });
  }
}

// A map file's header or directory from our server: kept with the map pieces, so it is trimmed too.
async function indexPiece(req) {
  const cache = await caches.open(MAP_CACHE);
  try {
    const res = await fetch(req);
    if (res.ok) { await cache.put(req, res.clone()); trim(cache); }
    return res;
  } catch (err) {
    const hit = await cache.match(req);
    if (hit) return hit;
    throw err;
  }
}

let trimming = false;
async function trim(cache) {
  if (trimming) return;
  trimming = true;
  try {
    const keys = await cache.keys();          // oldest first
    for (const k of keys.slice(0, Math.max(0, keys.length - MAX_PIECES))) await cache.delete(k);
  } finally { trimming = false; }
}

/* The page asks how much is kept, or to forget it all. */
self.addEventListener("message", async (event) => {
  const port = event.ports[0];
  if (!port) return;
  if (event.data === "count") port.postMessage((await (await caches.open(MAP_CACHE)).keys()).length);
  if (event.data === "clear") { await caches.delete(MAP_CACHE); await caches.delete(PAGE_CACHE); port.postMessage(0); }
});
