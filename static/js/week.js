// The matchup on This week. The page is complete without it: this only measures where the words end, so that
// the picture starts right under them, and lets the two sides come together once.
(function () {
  "use strict";
  const arena = document.querySelector(".arena");
  if (!arena) return;
  const picture = arena.querySelector(".bg");
  const bands = arena.querySelectorAll(".lu > li");

  function fit() {
    const box = picture.getBoundingClientRect();
    const scores = Array.from(arena.querySelectorAll(".sd .pj"));
    const words_end = Math.max.apply(null, scores.map(function (line) { return line.getBoundingClientRect().bottom; }));
    arena.style.setProperty("--txt", Math.round(words_end - box.top + 12) + "px");
    if (!window.matchMedia("(min-width: 1180px)").matches) return;

    // Wide: each band hangs where the line passes it.
    arena.style.setProperty("--hh", box.height);
    arena.style.setProperty("--s0", Math.round(bands[0].getBoundingClientRect().top - box.top - 4) + "px");
    bands.forEach(function (band) {
      const pair = band.querySelector(".pair").getBoundingClientRect();
      const middle = pair.top + pair.height / 2 - box.top;
      band.style.setProperty("--yo", (1 - 2 * middle / box.height).toFixed(4));
    });
  }

  fit();
  if (document.fonts) document.fonts.ready.then(fit);
  window.addEventListener("resize", fit);
  arena.addEventListener("toggle", fit, true);           // a row that opens makes the picture higher
  arena.classList.add("play");
})();
