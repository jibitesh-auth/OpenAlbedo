/* Home hero: the film loops for as long as the hero is on screen. It rests while scrolled
   away (saves battery and data) and stays on its first frame for people who ask their
   system for less motion. */
(() => {
  "use strict";
  const sec = document.querySelector("[data-hv]");
  if (!sec) return;
  const video = sec.querySelector("[data-hv-video]");
  if (!video) return;
  if (window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    video.removeAttribute("autoplay");
    video.pause();
    return;
  }
  const play = () => { const p = video.play(); if (p && p.catch) p.catch(() => {}); };
  if ("IntersectionObserver" in window) {
    new IntersectionObserver((e) => { if (e[0].isIntersecting) play(); else video.pause(); }, { threshold: 0.05 }).observe(sec);
  } else {
    play();
  }
  // Some browsers stop a looping muted video when the tab is hidden; start it again on return.
  document.addEventListener("visibilitychange", () => { if (!document.hidden) play(); });
})();
