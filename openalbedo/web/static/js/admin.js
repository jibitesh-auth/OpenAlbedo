/* Founders' console. Reads /api/v1/admin/overview once, then acts on single items.
   Everything is built with textContent, never innerHTML: reports carry text from strangers. */
(() => {
  "use strict";
  const root = document.querySelector("[data-console]");
  if (!root) return;
  const $ = (s) => root.querySelector(s);
  const el = (tag, cls, text) => { const n = document.createElement(tag); if (cls) n.className = cls; if (text !== undefined && text !== null) n.textContent = String(text); return n; };
  const num = (v) => (Number.isFinite(+v) ? (+v).toLocaleString() : "—");
  const when = (ts) => {
    if (!ts) return "—";
    const d = typeof ts === "number" ? new Date(ts * 1000) : new Date(ts);
    if (Number.isNaN(+d)) return String(ts);
    const days = Math.floor((Date.now() - d) / 86400000);
    if (days < 1) return "Today";
    if (days < 2) return "Yesterday";
    if (days < 30) return `${days} days ago`;
    return d.toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
  };
  const ROLE = {
    public_homeowner: "Member", municipal_admin: "Council admin", municipal_officer: "Council officer",
    municipal_readonly: "Council viewer", researcher: "Researcher",
  };
  let data = null;
  let queue = "roof";

  function toast(msg) {
    const t = $("[data-cn-toast]");
    t.textContent = msg; t.hidden = false;
    clearTimeout(toast.t); toast.t = setTimeout(() => { t.hidden = true; }, 2600);
  }

  async function api(url, opts = {}) {
    const res = await fetch(url, { credentials: "same-origin", headers: { "Content-Type": "application/json" }, ...opts });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(body.detail || `Request failed (${res.status})`);
    return body;
  }

  /* ---------- tabs ---------- */
  root.querySelectorAll("[data-cn-tab]").forEach((b) => b.addEventListener("click", () => {
    root.querySelectorAll("[data-cn-tab]").forEach((x) => x.classList.toggle("is-active", x === b));
    root.querySelectorAll("[data-cn-panel]").forEach((p) => { p.hidden = p.dataset.cnPanel !== b.dataset.cnTab; });
    history.replaceState(null, "", `#${b.dataset.cnTab}`);
  }));

  /* ---------- overview ---------- */
  function kpis(host, items) {
    host.replaceChildren(...items.map(([label, value, note]) => {
      const k = el("div", "cn-kpi");
      k.append(el("strong", "", value), el("span", "", label));
      if (note) k.append(el("small", "", note));
      return k;
    }));
  }

  function renderOverview() {
    const p = data.people, q = data.queue;
    const waiting = q.roof.length + q.map.length + q.places.length;
    kpis($("[data-cn-kpis]"), [
      ["Accounts", num(p.total), `${num(p.new_7d)} new this week`],
      ["Signed in this week", num(p.active_7d)],
      ["Deep Explorer projects", num(p.projects)],
      ["Buildings analysed", num(p.analyses)],
      ["Waiting for review", num(waiting)],
      ["Roofs learned", num(data.learning.roofs_observed)],
    ]);
    // Sign-ups by day: one bar per day, zeros included.
    const byDay = Object.fromEntries((p.signups_by_day || []).map((d) => [d.day, d.n]));
    const days = [];
    for (let i = 29; i >= 0; i--) { const d = new Date(Date.now() - i * 86400000); days.push(d.toISOString().slice(0, 10)); }
    const max = Math.max(1, ...days.map((d) => byDay[d] || 0));
    const bars = $("[data-cn-signups]");
    bars.replaceChildren(...days.map((d) => {
      const n = byDay[d] || 0;
      const b = el("i"); b.style.height = `${Math.max(2, (n / max) * 100)}%`; b.title = `${d}: ${n}`;
      if (!n) b.className = "is-zero";
      return b;
    }));
    const dem = $("[data-cn-demand]");
    if (!data.demand.length) dem.replaceChildren(el("li", "cn-empty", "No analyses yet."));
    else dem.replaceChildren(...data.demand.slice(0, 10).map((t) => {
      const [z, x, y] = t.tile.split("/").map(Number);
      const n = 2 ** z, lon = ((x + 0.5) / n) * 360 - 180;
      const lat = (Math.atan(Math.sinh(Math.PI * (1 - (2 * (y + 0.5)) / n))) * 180) / Math.PI;
      const li = el("li");
      const a = el("a", "", `${lat.toFixed(3)}, ${lon.toFixed(3)}`); a.href = `/maps?lon=${lon.toFixed(4)}&lat=${lat.toFixed(4)}&z=12`; a.target = "_blank"; a.rel = "noopener";
      li.append(a, el("span", "", `${num(t.requests)} analyses`));
      return li;
    }));
    const counts = { review: waiting, messages: data.inquiries.filter((m) => m.status === "open").length };
    root.querySelectorAll("[data-cn-count]").forEach((c) => { const v = counts[c.dataset.cnCount]; c.textContent = v ? v : ""; });
  }

  /* ---------- review ---------- */
  const QUEUE_TEXT = {
    roof: (r) => [`Roof is ${r.reported_material.replace(/_/g, " ")}`, r.model_material ? `We had: ${r.model_material}${r.model_albedo != null ? `, reflectance ${(+r.model_albedo).toFixed(2)}` : ""}` : ""],
    map: (r) => [`${r.kind.replace(/_/g, " ")}${r.name ? `: ${r.name}` : ""}`, ""],
    places: (r) => [`${r.name}${r.category ? ` · ${r.category}` : ""}`, ""],
  };
  function renderQueue() {
    root.querySelectorAll("[data-cn-queue]").forEach((b) => {
      const k = b.dataset.cnQueue;
      b.classList.toggle("is-active", k === queue);
      b.textContent = `${{ roof: "Roofs", map: "Map", places: "Places" }[k]} ${data.queue[k].length ? `(${data.queue[k].length})` : ""}`.trim();
    });
    const list = $("[data-cn-queue-list]");
    const items = data.queue[queue];
    if (!items.length) { list.replaceChildren(el("li", "cn-empty", "Nothing waiting. All caught up.")); return; }
    list.replaceChildren(...items.map((r) => {
      const id = r.report_id || r.id;
      const lat = +(r.lat ?? r.latitude), lon = +(r.lon ?? r.longitude);
      const [title, sub] = QUEUE_TEXT[queue](r);
      const li = el("li", "cn-item");
      const body = el("div", "cn-item-body");
      body.append(el("b", "", title));
      if (sub) body.append(el("span", "", sub));
      if (r.note || r.description) body.append(el("q", "", r.note || r.description));
      const meta = el("small", "", `${when(r.created_day || r.created_at)} · `);
      const a = el("a", "", "See the place"); a.href = `/explorer?lon=${lon}&lat=${lat}`; a.target = "_blank"; a.rel = "noopener";
      meta.append(a);
      body.append(meta);
      const acts = el("div", "cn-item-acts");
      const yes = el("button", "cn-btn is-yes", "Approve"); yes.type = "button";
      const no = el("button", "cn-btn", "Reject"); no.type = "button";
      const decide = async (approve) => {
        yes.disabled = no.disabled = true;
        try {
          if (queue === "places") {
            await api(`/api/v1/admin/community/places/${encodeURIComponent(id)}${approve ? "/approve" : ""}`, { method: approve ? "POST" : "DELETE" });
          } else {
            await api(`/api/v1/admin/contributions/${queue}/${encodeURIComponent(id)}/${approve ? "approve" : "reject"}`, { method: "POST" });
          }
          data.queue[queue] = data.queue[queue].filter((x) => (x.report_id || x.id) !== id);
          li.classList.add("is-gone");
          setTimeout(() => { renderQueue(); renderOverview(); }, 220);
          toast(approve ? "Approved" : "Rejected");
        } catch (e) { toast(e.message); yes.disabled = no.disabled = false; }
      };
      yes.addEventListener("click", () => decide(true));
      no.addEventListener("click", () => decide(false));
      acts.append(yes, no);
      li.append(body, acts);
      return li;
    }));
  }
  root.querySelectorAll("[data-cn-queue]").forEach((b) => b.addEventListener("click", () => { queue = b.dataset.cnQueue; renderQueue(); }));

  /* ---------- people ---------- */
  function renderPeople() {
    const q = ($("[data-cn-people-q]").value || "").trim().toLowerCase();
    const rows = data.people.recent.filter((u) => !q || `${u.full_name} ${u.email}`.toLowerCase().includes(q));
    const body = $("[data-cn-people]");
    if (!rows.length) { const tr = el("tr"); const td = el("td", "cn-empty", "No one matches."); td.colSpan = 7; tr.append(td); body.replaceChildren(tr); return; }
    body.replaceChildren(...rows.map((u) => {
      const tr = el("tr");
      if (!u.is_active) tr.className = "is-off";
      const name = el("td"); name.append(el("b", "", u.full_name)); if (u.is_owner) name.append(el("span", "cn-pill", "Founder"));
      tr.append(name, el("td", "", u.email), el("td", "", ROLE[u.role] || u.role), el("td", "", when(u.created_at)),
        el("td", "", when(u.last_login_at)), el("td", "", num(u.projects)));
      const act = el("td", "cn-right");
      if (!u.is_owner) {
        const b = el("button", "cn-btn", u.is_active ? "Suspend" : "Restore"); b.type = "button";
        b.addEventListener("click", async () => {
          if (u.is_active && !confirm(`Suspend ${u.email}? They are signed out at once and cannot sign in until restored.`)) return;
          b.disabled = true;
          try {
            await api(`/api/v1/admin/people/${encodeURIComponent(u.user_id)}/active`, { method: "POST", body: JSON.stringify({ is_active: !u.is_active }) });
            u.is_active = !u.is_active; renderPeople(); toast(u.is_active ? "Restored" : "Suspended");
          } catch (e) { toast(e.message); b.disabled = false; }
        });
        act.append(b);
      }
      tr.append(act);
      return tr;
    }));
  }
  $("[data-cn-people-q]").addEventListener("input", renderPeople);

  /* ---------- messages, model checks, activity ---------- */
  function renderRest() {
    const msgs = $("[data-cn-msgs]");
    if (!data.inquiries.length) msgs.replaceChildren(el("li", "cn-empty", "No messages yet."));
    else msgs.replaceChildren(...data.inquiries.map((m) => {
      const li = el("li", "cn-msg");
      const head = el("div", "cn-msg-head");
      head.append(el("b", "", m.name), el("span", "", `${m.organization ? `${m.organization} · ` : ""}${m.category} · ${when(m.created_at)}`));
      const mail = el("a", "", m.email); mail.href = `mailto:${m.email}`;
      li.append(head, mail, el("p", "", m.message));
      return li;
    }));
    const v = $("[data-cn-validation]");
    const f = (x) => (Number.isFinite(+x) ? `${(+x).toFixed(1)} °C` : "—");
    if (!data.validation.length) { const tr = el("tr"); const td = el("td", "cn-empty", "No checks run yet."); td.colSpan = 5; tr.append(td); v.replaceChildren(tr); }
    else v.replaceChildren(...data.validation.map((r) => {
      const tr = el("tr");
      tr.append(el("td", "", r.place), el("td", "", r.passes), el("td", "", f(r.rmse_day_night)), el("td", "", Number.isFinite(+r.bias_day_night) ? `${(+r.bias_day_night > 0 ? "+" : "")}${(+r.bias_day_night).toFixed(1)} °C` : "—"), el("td", "", f(r.rmse_afternoon)));
      return tr;
    }));
    const L = data.learning;
    kpis($("[data-cn-learning]"), [
      ["Roof readings kept", num(L.roofs_observed)], ["Areas requested", num(L.tiles_requested)],
      ["Roof reports", num(L.roof_reports)], ["Map reports", num(L.map_reports)], ["Contributors", num(L.contributors)],
      ["Buildings indexed", num(data.system.buildings_indexed)],
    ]);
    const log = $("[data-cn-audit]");
    if (!data.audit.length) log.replaceChildren(el("li", "cn-empty", "Nothing logged yet."));
    else log.replaceChildren(...data.audit.map((a) => {
      const li = el("li");
      li.append(el("span", "cn-log-what", a.action.replace(/_/g, " ")), el("span", "", a.actor_email || "server"),
        el("span", "", `${a.resource_type} ${a.resource_id || ""}`.trim()), el("time", "", when(a.created_at)));
      return li;
    }));
  }

  async function load() {
    try {
      data = await api("/api/v1/admin/overview");
    } catch (e) {
      $("[data-cn-kpis]").replaceChildren(el("p", "cn-empty", e.message));
      return;
    }
    renderOverview(); renderQueue(); renderPeople(); renderRest();
    const want = location.hash.slice(1);
    const tab = root.querySelector(`[data-cn-tab="${want}"]`);
    if (tab) tab.click();
  }
  load();
})();
