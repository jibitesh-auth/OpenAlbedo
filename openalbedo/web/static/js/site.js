/* OpenAlbedo Portal Enhancements (Homeowner & Municipal Workspaces) */
document.addEventListener("DOMContentLoaded", () => {
  const mobileToggle = document.getElementById("mobile-nav-toggle");
  const mobileDrawer = document.getElementById("mobile-nav-drawer");
  if (mobileToggle && mobileDrawer) {
    const closeMobileMenu = () => {
      mobileToggle.setAttribute("aria-expanded", "false");
      mobileDrawer.hidden = true;
    };
    mobileToggle.addEventListener("click", () => {
      const nextOpen = mobileToggle.getAttribute("aria-expanded") !== "true";
      mobileToggle.setAttribute("aria-expanded", nextOpen ? "true" : "false");
      mobileDrawer.hidden = !nextOpen;
    });
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && !mobileDrawer.hidden) closeMobileMenu();
    });
    window.addEventListener("resize", () => {
      if (window.innerWidth > 768 && !mobileDrawer.hidden) closeMobileMenu();
    });
  }

  const esc = (str) => String(str ?? "").replace(/[&<>"']/g, (ch) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]
  ));

  const renderPortalCard = (title, meta, href, linkText = "Open profile") => {
    const card = document.createElement("div");
    card.className = "portal-card";
    const info = document.createElement("div");
    const strong = document.createElement("strong");
    strong.textContent = title;
    const sub = document.createElement("div");
    sub.className = "muted-small";
    sub.textContent = meta;
    info.append(strong, sub);

    const link = document.createElement("a");
    link.className = "text-link";
    link.href = href;
    link.textContent = `${linkText} \u203A`;
    card.append(info, link);
    return card;
  };

  // Homeowner Portal Live Wiring
  const hoSavedList = document.getElementById("ho-saved-list");
  const hoHistList = document.getElementById("ho-history-list");
  if (hoSavedList) {
    fetch("/api/v1/homeowner/saved-buildings", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        const items = (d && d.items) || [];
        hoSavedList.replaceChildren();
        if (!items.length) {
          const empty = document.createElement("p");
          empty.className = "muted-small";
          empty.textContent = "No saved buildings yet. Search above or open the 3D Explorer to save a roof.";
          hoSavedList.appendChild(empty);
          return;
        }
        items.forEach((s) => {
          hoSavedList.appendChild(
            renderPortalCard(
              s.custom_label || s.building_name || s.building_id,
              s.locality || "Bhubaneswar",
              `/buildings/${encodeURIComponent(s.building_id)}`
            )
          );
        });
      })
      .catch(() => {});
  }

  if (hoHistList) {
    fetch("/api/v1/homeowner/history", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        const items = (d && d.items) || [];
        hoHistList.replaceChildren();
        if (!items.length) {
          const empty = document.createElement("p");
          empty.className = "muted-small";
          empty.textContent = "No analyses run yet.";
          hoHistList.appendChild(empty);
          return;
        }
        items.forEach((a) => {
          const alb = a.surface_albedo != null ? Number(a.surface_albedo).toFixed(2) : "--";
          hoHistList.appendChild(
            renderPortalCard(
              a.building_id,
              `${a.material || "Substrate pending"} \u00B7 \u03B1 = ${alb}`,
              `/buildings/${encodeURIComponent(a.building_id)}`,
              "View"
            )
          );
        });
      })
      .catch(() => {});
  }

  const hoSearchBtn = document.getElementById("ho-search-btn");
  const hoSearchInput = document.getElementById("ho-search-input");
  const hoSearchResults = document.getElementById("ho-search-results");
  if (hoSearchBtn && hoSearchInput && hoSearchResults) {
    const doHoSearch = async () => {
      const q = hoSearchInput.value.trim();
      if (!q) return;
      try {
        const r = await fetch(`/api/v1/buildings/search?q=${encodeURIComponent(q)}&limit=8`, { credentials: "same-origin" });
        if (!r.ok) return;
        const d = await r.json();
        const items = d.items || [];
        const grid = document.createElement("div");
        grid.className = "portal-grid";
        if (!items.length) {
          const msg = document.createElement("p");
          msg.className = "muted-small";
          msg.textContent = `No buildings matched "${q}".`;
          hoSearchResults.replaceChildren(msg);
          return;
        }
        items.forEach((b) => {
          grid.appendChild(
            renderPortalCard(
              b.name || b.building_id,
              `${b.locality || "Bhubaneswar"} \u00B7 ${Math.round(b.area_m2 || 0)} m\u00B2`,
              `/buildings/${encodeURIComponent(b.building_id)}`
            )
          );
        });
        hoSearchResults.replaceChildren(grid);
      } catch (_) {}
    };
    hoSearchBtn.addEventListener("click", doHoSearch);
    hoSearchInput.addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        doHoSearch();
      }
    });
  }

  // Municipal Portal Live Wiring
  const muniTable = document.getElementById("muni-buildings-table");
  if (muniTable) {
    fetch("/api/v1/municipal/overview", { credentials: "same-origin" })
      .then((r) => (r.ok ? r.json() : null))
      .then((ov) => {
        if (!ov) return;
        const set = (id, v) => {
          const el = document.getElementById(id);
          if (el) el.textContent = v != null ? Number(v).toLocaleString() : "--";
        };
        set("muni-total", ov.total_mapped_buildings);
        set("muni-calibrated", ov.calibrated_buildings ?? ov.buildings_with_satellite_analysis);
        set("muni-awaiting", ov.awaiting_analysis_buildings);
        set("muni-incomplete", ov.incomplete_buildings);
      })
      .catch(() => {});

    let latestMuniItems = [];
    const muniJurisdiction = document.getElementById("muni-jurisdiction-select");

    const loadMuniTable = async (q = "") => {
      try {
        const jur = muniJurisdiction ? muniJurisdiction.value : "";
        const params = new URLSearchParams({ q, limit: "25" });
        if (jur) params.set("jurisdiction", jur);
        const r = await fetch(`/api/v1/municipal/buildings?${params.toString()}`, { credentials: "same-origin" });
        if (!r.ok) {
          muniTable.innerHTML = `<p class="muted-small">Unable to load municipal queue (HTTP ${r.status}).</p>`;
          return;
        }
        const d = await r.json();
        const items = d.items || [];
        latestMuniItems = items;
        if (!items.length) {
          muniTable.innerHTML = `<p class="muted-small">No buildings matched your filter in this jurisdiction.</p>`;
          return;
        }
        muniTable.innerHTML = `<table><thead><tr><th>Building</th><th>Locality</th><th>Material</th><th>Albedo</th><th>Status</th><th></th></tr></thead><tbody>${
          items.map((b) => `<tr><td><strong>${esc(b.name || b.building_id)}</strong></td><td>${esc(b.locality || "\u2014")}</td><td>${esc(b.material || "\u2014")}</td><td>${b.albedo_surface != null ? Number(b.albedo_surface).toFixed(2) : "\u2014"}</td><td>${esc(b.verification_status || "unreviewed")}</td><td><a class="text-link" href="/buildings/${encodeURIComponent(b.building_id)}">Inspect \u203A</a></td></tr>`).join("")
        }</tbody></table>`;
      } catch (_) {
        muniTable.innerHTML = `<p class="muted-small">Network error loading municipal queue.</p>`;
      }
    };
    loadMuniTable();
    const muniBtn = document.getElementById("muni-search-btn");
    const muniInp = document.getElementById("muni-search-input");
    if (muniBtn && muniInp) {
      muniBtn.addEventListener("click", () => loadMuniTable(muniInp.value.trim()));
      muniInp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          loadMuniTable(muniInp.value.trim());
        }
      });
    }
    if (muniJurisdiction) {
      muniJurisdiction.addEventListener("change", () => loadMuniTable(muniInp ? muniInp.value.trim() : ""));
    }

    const paretoBtn = document.getElementById("btn-run-pareto");
    const paretoRes = document.getElementById("muni-pareto-result");
    if (paretoBtn && paretoRes) {
      paretoBtn.addEventListener("click", async () => {
        if (!latestMuniItems.length) {
          paretoRes.textContent = "Load at least one building in the queue first.";
          return;
        }
        const budget = Number(document.getElementById("muni-pareto-budget")?.value || 25000);
        const cost = Number(document.getElementById("muni-pareto-cost")?.value || 2.5);
        paretoBtn.disabled = true;
        try {
          const payload = {
            budget_usd: budget,
            cost_per_m2_usd: cost,
            buildings: latestMuniItems.map((b) => {
              const area = Math.max(10, Number(b.area_m2) || 120);
              const alb = Number(b.albedo_surface ?? 0.22);
              const eff = Math.max(0, area * Math.max(0, 0.72 - alb));
              return {
                building_id: b.building_id,
                roof_area_m2: area,
                effective_cool_area_m2: eff,
                indoor_wet_bulb_relief_c: Math.max(0.2, Number(b.relief_t_wb_c) || 1.6),
                indoor_wet_bulb_exceedance_c: 1.5,
                is_paint_blocked: Boolean(b.is_paint_blocked),
                s2_cell_token: b.locality || "BMC-CORE",
                estimated_occupants: Math.max(4, Math.round(area / 22)),
              };
            }),
          };
          const r = await fetch("/api/v1/scale/pareto-budget", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          const d = await r.json();
          paretoRes.innerHTML = `<strong>${d.buildings_selected} / ${d.buildings_evaluated} buildings selected</strong> &middot; $${Number(d.allocated_spend_usd).toLocaleString()} (${d.budget_utilization_pct}% budget) &middot; <strong>${Number(d.total_occupants_protected).toLocaleString()} occupants protected</strong>`;
        } catch (err) {
          paretoRes.textContent = `Optimizer error: ${err.message}`;
        } finally {
          paretoBtn.disabled = false;
        }
      });
    }

    const fleetBtn = document.getElementById("btn-run-fleet");
    const fleetRes = document.getElementById("muni-fleet-result");
    if (fleetBtn && fleetRes) {
      fleetBtn.addEventListener("click", async () => {
        if (!latestMuniItems.length) {
          fleetRes.textContent = "Load at least one building in the queue first.";
          return;
        }
        const crews = Math.max(1, Math.min(32, Number(document.getElementById("muni-fleet-crews")?.value || 3)));
        fleetBtn.disabled = true;
        try {
          const payload = {
            num_crews: crews,
            depot_lat: 20.296,
            depot_lon: 85.824,
            stops: latestMuniItems.map((b) => ({
              building_id: b.building_id,
              lat: Number(b.centroid_lat) || 20.296,
              lon: Number(b.centroid_lon) || 85.824,
              coating_volume_liters: Math.max(20, (Number(b.area_m2) || 120) * 0.45),
              drone_spray_flight_time_minutes: 12.0,
              priority_level: "HIGH_EQUITY",
              dispatch_status: "READY_FOR_DISPATCH",
            })),
          };
          const r = await fetch("/api/v1/scale/fleet-route", {
            method: "POST",
            credentials: "same-origin",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
          if (!r.ok) throw new Error(`HTTP ${r.status}`);
          const d = await r.json();
          fleetRes.innerHTML = `<strong>${d.num_crews} crews &middot; ${d.total_stops} stops</strong> &middot; ${d.total_route_km} km &middot; ${Math.round(d.total_coating_liters)} L coating &middot; <strong>${d.makespan_hours} hrs makespan</strong>`;
        } catch (err) {
          fleetRes.textContent = `Fleet routing error: ${err.message}`;
        } finally {
          fleetBtn.disabled = false;
        }
      });
    }
  }

  // Save Building button on Building Profile
  const saveBuildingBtn = document.getElementById("btn-save-building");
  if (saveBuildingBtn) {
    saveBuildingBtn.addEventListener("click", async () => {
      const buildingId = saveBuildingBtn.getAttribute("data-building-id");
      if (!buildingId) return;
      saveBuildingBtn.disabled = true;
      try {
        const r = await fetch("/api/v1/homeowner/saved-buildings", {
          method: "POST",
          credentials: "same-origin",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ building_id: buildingId }),
        });
        if (!r.ok) {
          saveBuildingBtn.textContent = r.status === 401 ? "Sign in required" : `Error (${r.status})`;
          saveBuildingBtn.disabled = false;
          return;
        }
        saveBuildingBtn.textContent = "Saved to account";
      } catch (_) {
        saveBuildingBtn.textContent = "Save failed";
        saveBuildingBtn.disabled = false;
      }
    });
  }

  // City Report Grid Peak-Shaving Calculator
  const cityGridPanel = document.getElementById("city-grid-panel");
  if (cityGridPanel) {
    const calcGrid = async () => {
      const coolKm2 = Number(cityGridPanel.getAttribute("data-cool-km2")) || 11.635;
      const solar = Number(cityGridPanel.getAttribute("data-solar")) || 920;
      const acPct = Math.max(5, Math.min(100, Number(document.getElementById("grid-ac-pct")?.value || 45))) / 100;
      const feederMw = Math.max(10, Number(document.getElementById("grid-feeder-mw")?.value || 250));
      try {
        const r = await fetch("/api/v1/scale/grid-peak-shaving", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            total_effective_cool_area_m2: coolKm2 * 1_000_000,
            peak_solar_irradiance_w_m2: solar,
            ac_penetration_rate: acPct,
            ac_cop: 2.8,
            feeder_capacity_mw: feederMw,
          }),
        });
        if (!r.ok) return;
        const g = await r.json();
        const set = (id, v) => { const el = document.getElementById(id); if (el) el.textContent = v; };
        set("cr-grid-mwth", `${Number(g.peak_solar_heat_rejected_mw).toLocaleString()} MW`);
        set("cr-grid-mwe", `${Number(g.avoided_ac_electrical_load_mw).toLocaleString()} MW`);
        set("cr-grid-headroom", `+${g.transformer_headroom_gain_pct}%`);
        set("cr-grid-usd", `$${Number(g.daily_peak_grid_value_usd).toLocaleString()}/day`);
      } catch (_) {}
    };
    calcGrid();
    const gridBtn = document.getElementById("btn-city-grid-calc");
    if (gridBtn) gridBtn.addEventListener("click", calcGrid);
  }
});
