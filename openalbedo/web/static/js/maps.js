/* OpenAlbedo Maps page. The map itself comes from openalbedo-maps.js, the same script any
   developer uses (/sdk/maps.js): region files stream from Hugging Face as the map moves.
   Satellite view uses Esri World Imagery with labels from our map on top. */
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const status = $("[data-mp-status]");
  const params = new URLSearchParams(location.search);
  const start = [parseFloat(params.get("lon")), parseFloat(params.get("lat"))];
  const startZ = parseFloat(params.get("z"));

  const map = OpenAlbedoMaps.map({
    container: "mp-map",
    center: Number.isFinite(start[0]) && Number.isFinite(start[1]) ? start : [15, 22],
    zoom: Number.isFinite(startZ) ? startZ : 1.6,
    minZoom: 0.8,
    hash: "map",
    onStatus: (text) => { status.textContent = text; },
  });
  map.addControl(new maplibregl.NavigationControl(), "top-right");
  map.addControl(new maplibregl.ScaleControl({ unit: "metric" }), "bottom-right");
  map.addControl(new maplibregl.GeolocateControl({ trackUserLocation: false }), "top-right");

  const SAT = "mp-satellite";

  /* map or satellite */
  function setView(view) {
    document.querySelectorAll("[data-mp-view]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.mpView === view)));
    if (view === "satellite" && !map.getLayer(SAT)) {
      if (!map.getSource(SAT)) {
        map.addSource(SAT, {
          type: "raster", tileSize: 256, maxzoom: 19,
          tiles: ["https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}"],
          attribution: "Imagery © Esri, Maxar, Earthstar Geographics and the GIS User Community",
        });
      }
      map.addLayer({ id: SAT, type: "raster", source: SAT });
      // imagery covers every fill and line; labels go back on top
      (map.getStyle().layers || []).filter((l) => l.type === "symbol").forEach((l) => map.moveLayer(l.id));
    } else if (view === "map" && map.getLayer(SAT)) {
      map.removeLayer(SAT);
    }
  }
  document.querySelectorAll("[data-mp-view]").forEach((b) => b.addEventListener("click", () => setView(b.dataset.mpView)));

  /* theme */
  $("[data-mp-theme]").addEventListener("click", async (e) => {
    const next = map.openalbedo.theme === "light" ? "dark" : "light";
    e.currentTarget.setAttribute("aria-pressed", String(next === "dark"));
    e.currentTarget.textContent = next === "dark" ? "Light" : "Dark";
    await map.openalbedo.setTheme(next);
  });

  /* 3D: tilt the map; buildings stand up from zoom 15 */
  $("[data-mp-3d]").addEventListener("click", (e) => {
    const on = map.getPitch() < 10;
    e.currentTarget.setAttribute("aria-pressed", String(on));
    map.easeTo(on ? { pitch: 60, zoom: Math.max(map.getZoom(), 16.5) } : { pitch: 0, bearing: 0 });
  });
  map.on("pitchend", () => $("[data-mp-3d]").setAttribute("aria-pressed", String(map.getPitch() >= 10)));

  /* offline: maps-sw.js keeps what is read; Save offline reads every tile of the view now */
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/maps-sw.js", { scope: "/maps" }).catch(() => {});

  /* install as an app: the browser offers it once the page qualifies; the button shows only then */
  const installBtn = $("[data-mp-install]");
  let installPrompt = null;
  window.addEventListener("beforeinstallprompt", (e) => { e.preventDefault(); installPrompt = e; installBtn.hidden = false; });
  window.addEventListener("appinstalled", () => { installPrompt = null; installBtn.hidden = true; status.textContent = "OpenAlbedo Maps is installed. Open it from your home screen."; });
  installBtn.addEventListener("click", async () => {
    if (!installPrompt) return;
    installPrompt.prompt();
    await installPrompt.userChoice.catch(() => null);
    installPrompt = null; installBtn.hidden = true;
  });
  const MAX_SAVE = 2500;
  const tileXY = (lon, lat, z) => {
    const n = 2 ** z, r = (Math.max(-85.05, Math.min(85.05, lat)) * Math.PI) / 180;
    return [Math.floor(((lon + 180) / 360) * n), Math.floor(((1 - Math.log(Math.tan(r) + 1 / Math.cos(r)) / Math.PI) / 2) * n)];
  };
  function tilesIn(b, z0, z1) {
    const out = [];
    for (let z = z0; z <= z1; z++) {
      const [x0, y0] = tileXY(b.getWest(), b.getNorth(), z), [x1, y1] = tileXY(b.getEast(), b.getSouth(), z);
      for (let x = x0; x <= x1; x++) for (let y = y0; y <= y1; y++) out.push([z, x, y]);
    }
    return out;
  }
  const saveBtn = $("[data-mp-save]");
  saveBtn.addEventListener("click", async () => {
    if (!navigator.serviceWorker || !navigator.serviceWorker.controller) {
      status.textContent = "Saving needs this page to be opened once more. Reload, then try again."; return;
    }
    if (map.getZoom() < 10) { status.textContent = "Zoom in to a city or smaller to save it."; return; }
    const b = map.getBounds(), c = map.getCenter();
    saveBtn.disabled = true;
    try {
      const res = await fetch(`/api/v1/map/regions/at?lat=${c.lat.toFixed(5)}&lon=${c.lng.toFixed(5)}`);
      const r = ((await res.json()).regions || [])[0];
      if (!r) { status.textContent = "There is no map here to save yet."; return; }
      const abs = (u) => new URL(u, location.href).href;
      const jobs = tilesIn(b, Math.max(0, Math.floor(map.getZoom()) - 1), r.maxzoom || 14).map((t) => [abs(r.url), t]);
      if (r.buildings_url) tilesIn(b, 13, 15).forEach((t) => jobs.push([abs(r.buildings_url), t]));
      if (jobs.length > MAX_SAVE) { status.textContent = "This view is too big to save. Zoom in a little."; return; }
      const files = new Map();
      let done = 0;
      const next = async () => {
        while (jobs.length) {
          const [url, [z, x, y]] = jobs.pop();
          if (!files.has(url)) files.set(url, OpenAlbedoMaps.file(url));
          try { await files.get(url).getZxy(z, x, y); } catch (_) { /* a tile that is not there */ }
          done++;
          if (done % 25 === 0) status.textContent = `Saving the map for offline use… ${done} pieces`;
        }
      };
      await Promise.all([next(), next(), next(), next(), next(), next()]);
      // The road squares of the view, for directions without a connection.
      if (r.roads_url) {
        const roads = OpenAlbedoRouting.open(abs(r.roads_url));
        const idx = await roads.ready();
        const d = idx.cell_deg;
        // The squares of the view and one ring around them: a route often runs a little outside.
        for (let ix = Math.floor(b.getWest() / d) - 1; ix <= Math.floor(b.getEast() / d) + 1; ix++) {
          for (let iy = Math.floor(b.getSouth() / d) - 1; iy <= Math.floor(b.getNorth() / d) + 1; iy++) await roads.square(`${ix}_${iy}`);
        }
      }
      status.textContent = `Saved. This area${r.roads_url ? " and its directions" : ""} now work without a connection.`;
    } catch (_) {
      status.textContent = "Saving stopped. Check your connection and try again.";
    } finally { saveBtn.disabled = false; }
  });

  /* Help the map: answer short questions about one spot on the satellite picture */
  const game = $("[data-mp-game]"), gamePrompt = $("[data-mp-game-prompt]"), gameAnswers = $("[data-mp-game-answers]");
  const gamePoints = $("[data-mp-game-points]"), gameNote = $("[data-mp-game-note]");
  const gamePin = new maplibregl.Marker({ color: "#f5b400" });
  const ANSWER = { yes: "Yes", no: "No", unsure: "Not sure", concrete: "Concrete", metal: "Metal sheet",
                   tiles: "Tiles", thatch: "Thatch or grass", other: "Something else" };
  let gameOn = false, gameArea = null;
  async function nextTask(task) {
    gameAnswers.replaceChildren();
    try {
      if (!task) {
        const b = gameArea;
        const res = await fetch(`/api/v1/map/game/task?west=${b[0]}&south=${b[1]}&east=${b[2]}&north=${b[3]}`);
        task = await res.json();
        if (!res.ok) throw new Error(task.detail || "");
      }
    } catch (e) { gamePrompt.textContent = e.message || "No connection. Try again."; return; }
    if (!gameOn) return;
    gamePin.setLngLat([task.lon, task.lat]).addTo(map);
    // Centre the spot in the part of the map the question card leaves free.
    const box = map.getContainer().getBoundingClientRect(), cr = game.getBoundingClientRect();
    const padding = { top: 0, left: 0, right: 0, bottom: 0 };
    if (box.width > 720) padding.left = Math.max(0, cr.right - box.left + 16);            // card at the side
    else if (cr.top - box.top < box.height / 2) padding.top = Math.max(0, cr.bottom - box.top); // card on top
    else padding.bottom = Math.max(0, box.bottom - cr.top);                               // card at the bottom
    map.jumpTo({ center: [task.lon, task.lat], zoom: 19, pitch: 0, bearing: 0, padding });
    gamePrompt.textContent = task.prompt;
    task.answers.forEach((a) => {
      const btn = document.createElement("button"); btn.type = "button"; btn.className = "mp-chip"; btn.textContent = ANSWER[a] || a;
      btn.addEventListener("click", async () => {
        gameAnswers.querySelectorAll("button").forEach((x) => { x.disabled = true; });
        try {
          const res = await fetch("/api/v1/map/game/answer", { method: "POST", headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ code: task.code, question: task.question, answer: a }) });
          const body = await res.json();
          if (!res.ok) throw new Error(body.detail || "");
          gamePoints.textContent = body.points;
          gameNote.textContent = body.agreed ? `People agree: ${ANSWER[body.agreed] || body.agreed}.` : "Thank you.";
          nextTask(body.next || null);
        } catch (e) { gamePrompt.textContent = e.message || "That did not go through. Try again."; nextTask(task); }
      });
      gameAnswers.append(btn);
    });
  }
  $("[data-mp-game-open]").addEventListener("click", () => {
    if (map.getZoom() < 12) { status.textContent = "Zoom in to a town or city first, then Help the map."; return; }
    const b = map.getBounds();
    gameArea = [b.getWest(), b.getSouth(), b.getEast(), b.getNorth()].map((v) => v.toFixed(5));
    gameOn = true; game.hidden = false; card.hidden = true;
    setView("satellite");
    nextTask(null);
  });
  $("[data-mp-game-close]").addEventListener("click", () => {
    gameOn = false; game.hidden = true; gamePin.remove(); setView("map");
    map.setPadding({ top: 0, left: 0, right: 0, bottom: 0 });
  });

  /* search */
  const q = $("[data-mp-q]"), list = $("[data-mp-sugs]");
  const fix = $("[data-mp-fix]"), fixStatus = $("[data-mp-fix-status]");
  let sAbort, sTimer, prepTimer, wantFirst = null, shownFor = "";
  const seen = new Map(); // answers already fetched: going back a letter is instant
  function openFixFor(name) {
    list.hidden = true;
    fix.hidden = false; fixStatus.textContent = "Move the map so the centre is on the place, then send.";
    $("[data-mp-fix-kind]").value = "missing_place";
    $("[data-mp-fix-name]").value = name;
    $("[data-mp-fix-note]").focus();
  }
  function show(text, body) {
    const items = (body.places || []).filter((s) => Number.isFinite(+s.lat) && Number.isFinite(+s.lon));
    const rows = [];
    if (body.note) { const li = document.createElement("li"); li.className = "mp-sug-note"; li.textContent = body.note; rows.push(li); }
    items.forEach((s) => {
      const li = document.createElement("li"); const btn = document.createElement("button"); btn.type = "button";
      const b = document.createElement("b"); b.textContent = s.name || s.label || "Place";
      const sm = document.createElement("small"); sm.textContent = s.label || s.country || "";
      btn.append(b, sm);
      btn.addEventListener("click", () => {
        list.hidden = true; q.value = b.textContent; q.blur();
        map.openalbedo.prepare(+s.lon, +s.lat, +s.zoom || 17, 1);
        goTo(+s.lon, +s.lat, +s.zoom || 17);
        openCard(+s.lon, +s.lat, b.textContent);
      });
      li.append(btn); rows.push(li);
    });
    // Anything we do not know yet, people can add: the next person finds it.
    const li = document.createElement("li"); const add = document.createElement("button"); add.type = "button"; add.className = "mp-sug-add";
    add.textContent = items.length && !body.note ? "Not here? Add it to the map" : `Add "${text}" to the map`;
    add.addEventListener("click", () => openFixFor(text));
    li.append(add); rows.push(li);
    list.replaceChildren(...rows);
    list.hidden = false; shownFor = text;
    // The first answer is the likely pick: once typing pauses, start reading its map, before the click.
    clearTimeout(prepTimer);
    if (items[0]) prepTimer = setTimeout(() => map.openalbedo.prepare(+items[0].lon, +items[0].lat, +items[0].zoom || 17, 0), 300);
    // Enter was pressed before the answer came: take the first place now.
    if (wantFirst && wantFirst === text) { wantFirst = null; const first = list.querySelector("button:not(.mp-sug-add)"); if (first) first.click(); }
  }
  // A city is shown whole, a shop up close. Far jumps go quickly instead of a long flight.
  function goTo(lon, lat, zoom) {
    const from = map.getCenter();
    const km = 111 * Math.hypot(lat - from.lat, (lon - from.lng) * Math.cos(lat * Math.PI / 180));
    if (km > 2000) map.flyTo({ center: [lon, lat], zoom, speed: 2.4, curve: 1.6, maxDuration: 2500, essential: true });
    else map.flyTo({ center: [lon, lat], zoom, maxDuration: 2000, essential: true });
  }
  q.addEventListener("input", () => {
    clearTimeout(sTimer);
    wantFirst = null;
    const text = q.value.trim();
    if (text.length < 2) { list.hidden = true; return; }
    const c = map.getCenter();
    const key = `${text.toLowerCase()}|${c.lat.toFixed(1)}|${c.lng.toFixed(1)}`;
    if (seen.has(key)) { show(text, seen.get(key)); return; }
    sTimer = setTimeout(async () => {
      if (sAbort) sAbort.abort(); sAbort = new AbortController();
      try {
        const res = await fetch(`/api/v1/map/search?q=${encodeURIComponent(text)}&limit=6&lat=${c.lat}&lon=${c.lng}`, { signal: sAbort.signal });
        const body = await res.json();
        if (!res.ok) throw new Error(body.detail || "search failed");
        seen.set(key, body);
        if (q.value.trim() === text) show(text, body);
      } catch (err) {
        if (err.name !== "AbortError" && q.value.trim() === text) {
          const li = document.createElement("li"); li.className = "mp-sug-note";
          li.textContent = "Search is not answering. Check your connection and try again.";
          list.replaceChildren(li); list.hidden = false;
        }
      }
    }, 120);
  });
  /* suggest an edit */
  $("[data-mp-fix-open]").addEventListener("click", () => { fix.hidden = false; fixStatus.textContent = ""; $("[data-mp-fix-kind]").focus(); });
  $("[data-mp-fix-close]").addEventListener("click", () => { fix.hidden = true; });
  fix.addEventListener("submit", async (e) => {
    e.preventDefault();
    const c = map.getCenter();
    if (map.getZoom() < 14) { fixStatus.textContent = "Zoom in closer to the spot first."; return; }
    fixStatus.textContent = "Sending…";
    try {
      const res = await fetch("/api/v1/contribute/map-report", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ lon: c.lng, lat: c.lat, kind: $("[data-mp-fix-kind]").value,
          name: $("[data-mp-fix-name]").value.trim(), note: $("[data-mp-fix-note]").value.trim() }),
      });
      const body = await res.json().catch(() => ({}));
      if (!res.ok) { fixStatus.textContent = body.detail || "That did not go through. Try again."; return; }
      fixStatus.textContent = body.points_awarded ? "Thank you. You earned a point." : "Thank you. We will review it.";
      $("[data-mp-fix-name]").value = ""; $("[data-mp-fix-note]").value = "";
    } catch (_) { fixStatus.textContent = "No connection. Try again."; }
  });

  /* place card: tap the map to see where a spot is, its Plus Code, and what is near it */
  const card = $("[data-mp-card]"), cardTitle = $("[data-mp-card-title]"), cardText = $("[data-mp-card-text]");
  const cardCode = $("[data-mp-card-code]"), cardList = $("[data-mp-card-list]");
  const pin = new maplibregl.Marker({ color: "#1252cf" });
  let here = null, nearMarkers = [], cardAbort;
  const LABEL = { hospital: "hospitals", police: "police stations", fuel: "fuel stations", pharmacy: "pharmacies" };
  const metres = (m) => (m < 1000 ? `${m} m` : `${(m / 1000).toFixed(1)} km`);
  function clearNear() {
    nearMarkers.forEach((m) => m.remove()); nearMarkers = [];
    cardList.hidden = true; cardList.replaceChildren();
    card.querySelectorAll("[data-mp-near]").forEach((b) => b.setAttribute("aria-pressed", "false"));
  }
  async function openCard(lon, lat, title) {
    here = { lon, lat, where: null };
    clearNear();
    pin.setLngLat([lon, lat]).addTo(map);
    cardTitle.textContent = title || "This place";
    cardText.textContent = "Finding the address…";
    cardCode.textContent = "";
    card.hidden = false;
    if (cardAbort) cardAbort.abort();
    cardAbort = new AbortController();
    try {
      const res = await fetch(`/api/v1/map/where?lat=${lat.toFixed(6)}&lon=${lon.toFixed(6)}`, { signal: cardAbort.signal });
      if (!res.ok) throw new Error(String(res.status));
      const w = await res.json();
      here.where = w;
      if (!title) cardTitle.textContent = (w.road && (w.road.name || w.road.ref)) || w.locality || w.city || "This place";
      cardText.textContent = w.text;
      cardCode.textContent = w.short_code || w.plus_code;
    } catch (e) {
      if (e.name === "AbortError") return;
      cardText.textContent = "The address could not be found. Try again.";
    }
  }
  map.on("click", (e) => {
    // A named place under the finger gives the card its title.
    const hit = map.queryRenderedFeatures(e.point).find((f) => f.layer.type === "symbol" && f.properties && f.properties.name);
    openCard(e.lngLat.lng, e.lngLat.lat, hit ? (hit.properties["name:en"] || hit.properties.name) : null);
  });
  $("[data-mp-card-close]").addEventListener("click", () => { card.hidden = true; pin.remove(); clearNear(); here = null; });
  $("[data-mp-card-copy]").addEventListener("click", async (e) => {
    const text = cardCode.textContent;
    if (!text) return;
    try { await navigator.clipboard.writeText(text); e.currentTarget.textContent = "Copied"; } catch (_) { e.currentTarget.textContent = "Select and copy"; }
    const btn = e.currentTarget; setTimeout(() => { btn.textContent = "Copy"; }, 1600);
  });
  $("[data-mp-card-share]").addEventListener("click", async () => {
    if (!here) return;
    const url = `${location.origin}/maps?lat=${here.lat.toFixed(6)}&lon=${here.lon.toFixed(6)}&z=17`;
    const text = here.where ? `${here.where.text} (${here.where.short_code || here.where.plus_code})` : cardTitle.textContent;
    if (navigator.share) { try { await navigator.share({ title: cardTitle.textContent, text, url }); return; } catch (_) { /* cancelled */ } }
    try { await navigator.clipboard.writeText(text + "\n" + url); cardText.textContent = "Link copied. " + (here.where ? here.where.text : ""); } catch (_) { prompt("Copy this link", url); }
  });
  card.querySelectorAll("[data-mp-near]").forEach((b) => b.addEventListener("click", async () => {
    if (!here) return;
    const kind = b.dataset.mpNear;
    const again = b.getAttribute("aria-pressed") === "true";
    clearNear();
    if (again) return;
    b.setAttribute("aria-pressed", "true");
    cardList.hidden = false;
    const note = (t) => { const li = document.createElement("li"); li.className = "mp-sug-note"; li.textContent = t; cardList.replaceChildren(li); };
    note(`Finding ${LABEL[kind]}…`);
    try {
      const res = await fetch(`/api/v1/map/nearby?lat=${here.lat.toFixed(6)}&lon=${here.lon.toFixed(6)}&type=${kind}&radius_km=10&limit=8`);
      const body = await res.json();
      const places = body.places || [];
      if (!places.length) { note(`No ${LABEL[kind]} found within 10 km.`); return; }
      const rows = places.map((p) => {
        const li = document.createElement("li"); const btn = document.createElement("button"); btn.type = "button";
        const name = document.createElement("b"); name.textContent = p.name;
        const sm = document.createElement("small"); sm.textContent = `${metres(p.distance_m)} ${p.direction}` + (p.address ? ` · ${p.address}` : "");
        btn.append(name, sm);
        btn.addEventListener("click", () => map.flyTo({ center: [p.lon, p.lat], zoom: 17 }));
        li.append(btn);
        if (p.phone || p.website) {
          const links = document.createElement("p"); links.className = "mp-card-links";
          if (p.phone) { const a = document.createElement("a"); a.href = "tel:" + p.phone.replace(/[^+0-9]/g, ""); a.textContent = "Call " + p.phone; links.append(a); }
          if (p.website && /^https?:\/\//i.test(p.website)) {
            const a = document.createElement("a"); a.href = p.website; a.target = "_blank"; a.rel = "noopener noreferrer nofollow";
            a.textContent = "Website"; links.append(a);
          }
          li.append(links);
        }
        nearMarkers.push(new maplibregl.Marker({ color: "#d4351c", scale: 0.7 }).setLngLat([p.lon, p.lat]).addTo(map));
        return li;
      });
      cardList.replaceChildren(...rows);
      const b2 = new maplibregl.LngLatBounds([here.lon, here.lat], [here.lon, here.lat]);
      places.forEach((p) => b2.extend([p.lon, p.lat]));
      map.fitBounds(b2, { padding: { top: 80, bottom: 80, left: Math.min(420, window.innerWidth / 2), right: 80 }, maxZoom: 16 });
    } catch (_) { note("No connection. Try again."); }
  }));

  /* directions: worked out on this device from the region's road file, no server */
  const dir = $("[data-mp-dir]"), dirA = $("[data-mp-dir-a]"), dirB = $("[data-mp-dir-b]");
  const dirSum = $("[data-mp-dir-sum]"), dirSteps = $("[data-mp-dir-steps]"), dirSay = $("[data-mp-dir-say]");
  const ARROW = { straight: "↑", "slight left": "↖", "slight right": "↗", left: "←", right: "→",
                  "sharp left": "↙", "sharp right": "↘", uturn: "↶", roundabout: "↻", arrive: "◉" };
  let shownTurns = [];
  const ROUTE = "mp-route";
  const roadFiles = new Map();          // url -> OpenAlbedoRouting road file, kept for the next route
  let from = null, to = null, mode = "car", routeData = null, routeRun = 0;
  const startPin = new maplibregl.Marker({ color: "#127a3a", scale: 0.8 });
  const endPin = new maplibregl.Marker({ color: "#d4351c", scale: 0.8 });
  const nameOf = (p) => p.title || (p.where && p.where.text) || `${p.lat.toFixed(5)}, ${p.lon.toFixed(5)}`;
  const duration = (s) => { const m = Math.max(1, Math.round(s / 60)); return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`; };

  function drawRoute() {
    if (!routeData) return;
    if (!map.getSource(ROUTE)) map.addSource(ROUTE, { type: "geojson", data: routeData });
    else map.getSource(ROUTE).setData(routeData);
    if (!map.getLayer(ROUTE + "-casing")) {
      map.addLayer({ id: ROUTE + "-casing", type: "line", source: ROUTE, layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": "#0b3d91", "line-width": ["interpolate", ["linear"], ["zoom"], 8, 5, 16, 11] } });
      map.addLayer({ id: ROUTE, type: "line", source: ROUTE, layout: { "line-join": "round", "line-cap": "round" },
        paint: { "line-color": "#3b82f6", "line-width": ["interpolate", ["linear"], ["zoom"], 8, 3, 16, 7] } });
    }
  }
  function clearRoute() {
    routeData = null; routeRun++;
    [ROUTE, ROUTE + "-casing"].forEach((id) => { if (map.getLayer(id)) map.removeLayer(id); });
    if (map.getSource(ROUTE)) map.removeSource(ROUTE);
    dirSum.textContent = ""; dirSteps.hidden = true; dirSteps.replaceChildren(); dirSay.hidden = true; shownTurns = [];
    if ("speechSynthesis" in window) speechSynthesis.cancel();
  }
  // Read the instructions out, in the page's language voice, on this device.
  dirSay.addEventListener("click", () => {
    speechSynthesis.cancel();
    shownTurns.forEach((t, k) => {
      const far = t.distance_m >= 1000 ? `${(t.distance_m / 1000).toFixed(1)} kilometres` : `${Math.round(t.distance_m / 10) * 10} metres`;
      const line = k === shownTurns.length - 1 ? t.text : `${t.text}, then go ${far}.`;
      speechSynthesis.speak(new SpeechSynthesisUtterance(line));
    });
  });
  // Region layers and satellite imagery are added as the map moves; keep the route on top of them.
  map.on("idle", () => {
    if (!routeData) return;
    if (!map.getLayer(ROUTE)) { drawRoute(); return; }
    const layers = map.getStyle().layers;
    if (layers[layers.length - 1].id !== ROUTE) { map.moveLayer(ROUTE + "-casing"); map.moveLayer(ROUTE); }
  });

  async function roadsFor(a, b) {
    const at = async (p) => {
      const res = await fetch(`/api/v1/map/regions/at?lat=${p.lat.toFixed(5)}&lon=${p.lon.toFixed(5)}`);
      return res.ok ? (await res.json()).regions || [] : [];
    };
    const [ra, rb] = await Promise.all([at(a), at(b)]);
    const ids = new Set(rb.map((r) => r.id));
    const both = ra.filter((r) => r.roads_url && ids.has(r.id));
    if (!both.length) return null;
    const url = both[0].roads_url;
    if (!roadFiles.has(url)) roadFiles.set(url, OpenAlbedoRouting.open(url));
    return roadFiles.get(url);
  }

  async function findRoute() {
    dir.hidden = false;
    dirA.textContent = from ? nameOf(from) : "Your location";
    dirB.textContent = to ? nameOf(to) : "Tap the map, then Directions";
    if (from) startPin.setLngLat([from.lon, from.lat]).addTo(map); else startPin.remove();
    if (to) endPin.setLngLat([to.lon, to.lat]).addTo(map); else endPin.remove();
    clearRoute();
    if (!from || !to) { dirSum.textContent = !from ? "Tap where you start, then Start here." : ""; return; }
    const run = routeRun;
    dirSum.textContent = "Finding the way…";
    try {
      const roads = await roadsFor(from, to);
      if (run !== routeRun) return;
      if (!roads) { dirSum.textContent = "Directions are not ready for this area yet."; return; }
      const r = await roads.route(from, to, mode);
      if (run !== routeRun) return;
      routeData = { type: "Feature", properties: {}, geometry: { type: "LineString", coordinates: r.coordinates } };
      drawRoute();
      dirSum.replaceChildren();
      const b = document.createElement("b"); b.textContent = duration(r.duration_s);
      dirSum.append(b, ` · ${metres(r.distance_m)}`);
      // One row per turn: an arrow, what to do, and how far to go after it.
      shownTurns = r.instructions || [];
      const rows = shownTurns.map((t, k) => {
        const li = document.createElement("li"); li.className = "mp-turn";
        const arrow = document.createElement("span"); arrow.className = "mp-turn-arrow"; arrow.setAttribute("aria-hidden", "true");
        arrow.textContent = ARROW[t.type === "roundabout" ? "roundabout" : t.type === "arrive" ? "arrive" : t.modifier] || "↑";
        const txt = document.createElement("span"); txt.textContent = k === shownTurns.length - 1 && to.title ? `Arrive at ${to.title}` : t.text;
        li.append(arrow, txt);
        if (t.distance_m > 0) { const sm = document.createElement("small"); sm.textContent = metres(t.distance_m); li.append(sm); }
        li.addEventListener("click", () => map.easeTo({ center: t.location, zoom: Math.max(map.getZoom(), 16) }));
        return li;
      });
      dirSteps.replaceChildren(...rows); dirSteps.hidden = !rows.length; dirSay.hidden = !rows.length || !("speechSynthesis" in window);
      const bb = new maplibregl.LngLatBounds(r.coordinates[0], r.coordinates[0]);
      r.coordinates.forEach((c) => bb.extend(c));
      map.fitBounds(bb, { padding: { top: 80, bottom: 80, left: Math.min(420, window.innerWidth / 2), right: 80 }, maxZoom: 17 });
    } catch (e) {
      if (run === routeRun) dirSum.textContent = e.message || "No route found.";
    }
  }
  const herePoint = () => ({ lat: here.lat, lon: here.lon, where: here.where, title: cardTitle.textContent !== "This place" ? cardTitle.textContent : null });
  $("[data-mp-dir-to]").addEventListener("click", () => {
    if (!here) return;
    to = herePoint();
    if (from || !navigator.geolocation) { findRoute(); return; }
    dirSum.textContent = "Finding your location…"; dir.hidden = false;
    navigator.geolocation.getCurrentPosition(
      (p) => { from = { lat: p.coords.latitude, lon: p.coords.longitude, title: "Your location" }; findRoute(); },
      () => { from = null; findRoute(); },
      { enableHighAccuracy: true, timeout: 8000, maximumAge: 60000 });
  });
  $("[data-mp-dir-from]").addEventListener("click", () => { if (here) { from = herePoint(); findRoute(); } });
  dir.querySelectorAll("[data-mp-mode]").forEach((b) => b.addEventListener("click", () => {
    mode = b.dataset.mpMode;
    dir.querySelectorAll("[data-mp-mode]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
    findRoute();
  }));
  $("[data-mp-dir-clear]").addEventListener("click", () => {
    from = to = null; clearRoute(); startPin.remove(); endPin.remove(); dir.hidden = true;
  });

  q.addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      // Only the answer for exactly what is typed now; an older list may still be showing.
      const b = list.hidden || shownFor !== q.value.trim() ? null : list.querySelector("button:not(.mp-sug-add)");
      if (b) b.click(); else wantFirst = q.value.trim();  // picked when the answer comes
    }
    if (e.key === "Escape") list.hidden = true;
  });
  q.addEventListener("focus", () => { if (q.value.trim().length >= 2 && list.children.length) list.hidden = false; });
})();
