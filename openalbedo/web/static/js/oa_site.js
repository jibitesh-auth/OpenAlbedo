/* OpenAlbedo site-wide behaviour: nav theme over night sections, reveals, chapter index. */
(() => {
  "use strict";
  const nav = document.querySelector("[data-nav]");
  const nights = [...document.querySelectorAll("[data-nav-night]")];
  const drawer = document.getElementById("mobile-nav-drawer");

  function updateNav() {
    if (!nav) return;
    const probe = (nav.offsetHeight || 60) / 2;
    let night = false;
    for (const s of nights) {
      const r = s.getBoundingClientRect();
      if (r.top <= probe && r.bottom > probe) { night = true; break; }
    }
    if (drawer && !drawer.hidden) night = false;
    nav.setAttribute("data-theme", night ? "night" : "light");
    nav.classList.toggle("is-scrolled", window.scrollY > 8);
  }
  let ticking = false;
  const onScroll = () => {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(() => { ticking = false; updateNav(); });
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onScroll, { passive: true });
  document.getElementById("mobile-nav-toggle")?.addEventListener("click", () => setTimeout(updateNav, 0));
  updateNav();

  // Reveals
  const io = new IntersectionObserver((entries) => {
    entries.forEach((en) => {
      if (!en.isIntersecting) return;
      en.target.classList.add("is-in");
      io.unobserve(en.target);
    });
  }, { threshold: 0.14, rootMargin: "0px 0px -6% 0px" });
  document.querySelectorAll("[data-reveal]").forEach((el) => io.observe(el));

  // Chapter index highlighting
  const toc = [...document.querySelectorAll(".oa-toc a[href^='#']")];
  if (toc.length) {
    const map = new Map(toc.map((a) => [a.getAttribute("href").slice(1), a]));
    const cio = new IntersectionObserver((entries) => {
      entries.forEach((en) => {
        if (!en.isIntersecting) return;
        toc.forEach((a) => a.classList.remove("is-on"));
        map.get(en.target.id)?.classList.add("is-on");
      });
    }, { rootMargin: "-35% 0px -60% 0px" });
    map.forEach((_, id) => { const el = document.getElementById(id); if (el) cio.observe(el); });
  }
})();
