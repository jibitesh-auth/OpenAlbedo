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

  /* search */
  const q = $("[data-mp-q]"), list = $("[data-mp-sugs]");
  const fix = $("[data-mp-fix]"), fixStatus = $("[data-mp-fix-status]");
  let sAbort, sTimer;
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
        list.hidden = true; q.value = b.textContent;
        map.flyTo({ center: [+s.lon, +s.lat], zoom: 17 });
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
    list.hidden = false;
  }
  q.addEventListener("input", () => {
    clearTimeout(sTimer);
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
        seen.set(key, body);
        if (q.value.trim() === text) show(text, body);
      } catch (_) { /* aborted */ }
    }, 150);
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
  const dirSum = $("[data-mp-dir-sum]"), dirSteps = $("[data-mp-dir-steps]");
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
    dirSum.textContent = ""; dirSteps.hidden = true; dirSteps.replaceChildren();
  }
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
      // Short pieces between two parts of the same road are folded into it.
      const steps = [];
      r.steps.filter((s) => s.distance_m >= 40).forEach((s) => {
        const last = steps[steps.length - 1];
        if (last && last.name === s.name) last.distance_m += s.distance_m; else steps.push({ ...s });
      });
      const rows = steps.map((s) => {
        const li = document.createElement("li"); li.className = "mp-sug-note";
        li.textContent = `${s.name || "Unnamed road"} · ${metres(s.distance_m)}`;
        return li;
      });
      dirSteps.replaceChildren(...rows); dirSteps.hidden = !rows.length;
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

  q.addEventListener("keydown", (e) => { if (e.key === "Enter") { const b = list.querySelector("button"); if (b) b.click(); } if (e.key === "Escape") list.hidden = true; });
})();
