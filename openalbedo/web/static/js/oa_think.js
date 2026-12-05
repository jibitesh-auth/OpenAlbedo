/* The OpenAlbedo ring at work. While an analysis runs, the logo itself is the indicator:
   the ring turns with an eased, breathing rhythm, a soft light passes through the eight
   segments in turn, and a blurred glow of the same colours pulses behind it. The current
   stage is written underneath.

   const t = OAThink.start(mapContainer, ["Reading local weather", "Finding buildings", ...]);
   t.say("Running the heat model");   // optional: jump to a stage
   t.stop();                          // fades out and removes itself */
(() => {
  "use strict";
  // Clockwise from the top, as in the logo.
  const COLORS = ["#f79a1b", "#0f9b8a", "#1e86ea", "#1252cf", "#1e86ea", "#1aaee8", "#8cbc24", "#f2601d"];
  const ns = "http://www.w3.org/2000/svg";

  function segments(cls, animate) {
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 100 100");
    svg.setAttribute("class", cls);
    const R = 47, r = 26, gap = 3.2;
    const pt = (rad, deg) => {
      const a = (deg - 90) * Math.PI / 180;
      return [(50 + rad * Math.cos(a)).toFixed(2), (50 + rad * Math.sin(a)).toFixed(2)];
    };
    COLORS.forEach((c, i) => {
      const a0 = i * 45 + gap / 2, a1 = (i + 1) * 45 - gap / 2;
      const [x0, y0] = pt(R, a0), [x1, y1] = pt(R, a1), [x2, y2] = pt(r, a1), [x3, y3] = pt(r, a0);
      const path = document.createElementNS(ns, "path");
      path.setAttribute("d", `M${x0} ${y0} A${R} ${R} 0 0 1 ${x1} ${y1} L${x2} ${y2} A${r} ${r} 0 0 0 ${x3} ${y3} Z`);
      path.setAttribute("fill", c);
      if (animate) path.style.animationDelay = `${(i * 0.15).toFixed(2)}s`;
      svg.appendChild(path);
    });
    return svg;
  }

  function ring() {
    const box = document.createElement("div");
    box.className = "oa-ring-box";
    box.setAttribute("aria-hidden", "true");
    box.append(segments("oa-ring-glow", false), segments("oa-ring", true));
    return box;
  }

  function start(host, stages) {
    const box = document.createElement("div");
    box.className = "oa-thinking";
    box.setAttribute("role", "status");
    box.setAttribute("aria-live", "polite");
    const text = document.createElement("p");
    text.className = "oa-thinking-text";
    box.append(ring(), text);
    host.appendChild(box);
    requestAnimationFrame(() => box.classList.add("is-on"));

    const list = stages && stages.length ? stages : ["Working"];
    let i = 0, timer = null;
    const say = (s) => {
      text.classList.remove("is-in");
      void text.offsetWidth; // restart the fade
      text.textContent = s;
      text.classList.add("is-in");
    };
    say(list[0]);
    if (list.length > 1) {
      timer = setInterval(() => { if (i < list.length - 1) say(list[++i]); }, 4200);
    }
    return {
      say(s) { clearInterval(timer); timer = null; say(s); },
      stop() {
        clearInterval(timer);
        box.classList.remove("is-on");
        setTimeout(() => box.remove(), 350);
      },
    };
  }

  window.OAThink = { start };
})();
