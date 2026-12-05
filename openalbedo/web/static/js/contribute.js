// Contribute page: leaderboard, and your own points and public name.
(function () {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const leaders = $("[data-ct-leaders]");

  fetch("/api/v1/contribute/leaderboard").then((r) => r.json()).then((d) => {
    const rows = d.leaders || [];
    if (!rows.length) {
      leaders.innerHTML = '<li class="ct-empty">No names yet. Yours could be first.</li>';
    } else {
      leaders.replaceChildren(...rows.map((p) => {
        const li = document.createElement("li");
        const name = document.createElement("span"); name.textContent = p.name;
        const pts = document.createElement("b"); pts.textContent = `${p.points.toLocaleString()} pts`;
        const lvl = document.createElement("small"); lvl.textContent = p.level;
        name.append(" ", lvl); li.append(name, pts); return li;
      }));
    }
    const t = d.totals || {};
    $("[data-ct-totals]").textContent = `${(t.map_reports || 0).toLocaleString()} map edits and ${(t.roof_reports || 0).toLocaleString()} roof corrections so far.`;
  }).catch(() => { leaders.innerHTML = '<li class="ct-empty">The leaderboard could not load.</li>'; });

  const me = $("[data-ct-me]");
  if (!me) return;
  const line = $("[data-ct-me-line]"), nameEl = $("[data-ct-name]"), status = $("[data-ct-me-status]");
  const show = (m) => {
    line.textContent = `You have ${m.points} points: ${m.level}` + (m.rank ? `, rank ${m.rank}.` : ".");
    nameEl.value = m.public_name || "";
  };
  fetch("/api/v1/contribute/me").then((r) => r.ok ? r.json() : null).then((m) => m && show(m)).catch(() => {});
  me.addEventListener("submit", async (e) => {
    e.preventDefault();
    status.textContent = "Saving…";
    const res = await fetch("/api/v1/contribute/me", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ public_name: nameEl.value.trim() || null }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) { status.textContent = typeof body.detail === "string" ? body.detail : "Use 2 to 40 letters."; return; }
    show(body);
    status.textContent = body.public_name ? "Saved. You are on the leaderboard." : "Saved. You are hidden.";
  });
})();
