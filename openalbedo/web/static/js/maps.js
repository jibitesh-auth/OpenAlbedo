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
      btn.addEventListener("click", () => { list.hidden = true; q.value = b.textContent; map.flyTo({ center: [+s.lon, +s.lat], zoom: 17 }); });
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

  q.addEventListener("keydown", (e) => { if (e.key === "Enter") { const b = list.querySelector("button"); if (b) b.click(); } if (e.key === "Escape") list.hidden = true; });
})();
