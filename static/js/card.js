// The player card and the painting, drawn in the browser. The same markup as templates/_shared/cards.html:
// if you change it in one, change it in the other. tests/test_cards.py compares them.
//
// Everything takes a look, which cards.py works out and the page hands over as JSON:
//   box.innerHTML = Rifty.cardHtml(look, {role: "Mid", note: "Pick 12"});
//   Rifty.applyVars(box);                           the numbers for the CSS, see base.js. Never forget this line
//   Rifty.paint(box, look, mood);                   another painting for the page, with its colours
// Load it after base.js.
(function () {
  "use strict";

  // Names come from people. Without this a name with a < in it would become part of the page.
  function esc(text) {
    const signs = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&#34;", "'": "&#39;" };
    return String(text).replace(/[&<>"']/g, function (sign) { return signs[sign]; });
  }

  function image(address, more) {
    return '<img src="' + esc(address) + '" alt=""' + (more || "") + ">";
  }

  function windowHtml(look) {
    if (look.kind === "team") {
      const inside = look.logo ? '<img class="emblem" src="' + esc(look.logo) + '" alt="" loading="lazy">'
                               : '<b class="code">' + esc(look.code) + "</b>";
      return '<span class="win club on-' + look.logo_on + '" aria-hidden="true">' + inside + "</span>";
    }
    if (!look.painting && !look.photo) {
      return '<span class="win bare" data-vars="' + look.team_vars + '" aria-hidden="true"><b class="code">' + esc(look.initials) + "</b></span>";
    }
    const vars = [look.team_vars, look.face_vars, look.head_vars].join(";");
    let html = '<span class="win' + (look.photo ? "" : " solo") + '" data-vars="' + vars + '" aria-hidden="true">';
    if (look.painting_small) html += '<span class="ch">' + image(look.painting_small, ' loading="lazy"') + "</span>";
    if (look.photo) html += photoHtml(look, ' loading="lazy"');
    if (look.stand_in && !look.photo) html += "<i>" + esc(look.code) + "</i>";
    return html + "</span>";
  }

  function photoHtml(look, more) {
    return '<span class="pl"' + (look.photo_cut ? " data-cut" : "") + ">" + image(look.photo, more) + "</span>";
  }

  // The small card of a list. options: width in pixels, head: true for a square with his head
  function miniHtml(look, options) {
    options = options || {};
    const vars = options.width ? ' data-vars="--s:' + options.width + 'px"' : "";
    return '<span class="mini' + (options.head ? " head" : "") + '"' + vars + ' aria-hidden="true">' + windowHtml(look) + "</span>";
  }

  // options: number, say, role and note are text. bars is the picture that form_bars() made on the server.
  // in_form and thin are true or false.
  function cardHtml(look, options) {
    const o = Object.assign({ number: "", say: "", bars: "", role: "", note: "", in_form: false, thin: false }, options);
    let html = '<span class="card' + (o.thin ? " thin" : "") + (o.in_form ? " is-up" : "") + '" data-vars="' + look.name_vars + '">';
    html += windowHtml(look);
    if (o.in_form) html += '<b class="in-form">In form</b>';
    html += '<span class="card-cap"><b class="card-name">' + esc(look.name) + "</b>";
    if (o.number) {
      html += '<span class="card-line"><strong class="card-num">' + esc(o.number) + '<span class="sr">' + esc(o.say) + "</span></strong>" + o.bars + "</span>";
    }
    if (o.role) html += '<b class="card-role">' + esc(o.role) + "</b>";
    if (o.note) html += '<small class="card-note">' + esc(o.note) + "</small>";
    return html + "</span></span>";
  }

  // with_name: false leaves out the large name behind his head
  function paintingHtml(look, with_name) {
    const kinds = (look.photo ? "" : " alone") + (look.kind === "team" ? " of-team" : "") + (look.painting ? "" : " bare");
    const vars = [look.face_vars, look.head_vars, look.name_vars].join(";");
    let html = '<div class="paint' + kinds + '" aria-hidden="true"><span class="win" data-vars="' + vars + '">';
    if (look.painting) {
      html += '<span class="far">' + image(look.painting_small) + '</span><span class="ch">' + image(look.painting) + "</span>";
    }
    if (with_name !== false) html += '<b class="giant">' + esc(look.name) + "</b>";
    if (look.photo) html += photoHtml(look);
    return html + "</span></div>";
  }

  // Another painting for the page. The new one fades in over the old one, and the colours follow (scene.css).
  // box is <div id="paint">, which base.html makes. mood is one of those that moods_of() gives.
  function paint(box, look, mood, with_name) {
    const old = Array.from(box.children);
    box.insertAdjacentHTML("beforeend", paintingHtml(look, with_name));
    if (old.length) box.lastElementChild.classList.add("next");
    wear(mood);
    window.Rifty.applyVars(box);
    setTimeout(function () { old.forEach(function (painting) { painting.remove(); }); }, 460);
  }

  // The page puts on the colours of a painting.
  function wear(mood) {
    document.body.classList.toggle("day", mood.day);
    mood.vars.split(";").forEach(function (pair) {               // "--ground:#432242"
      const parts = pair.split(":");
      document.body.style.setProperty(parts[0], parts[1]);
    });
    document.querySelector('meta[name="theme-color"]').content = mood.sunk;
  }

  // On a painted page the header lies on the painting. Once you have scrolled, words come up behind it and it needs a ground.
  function watchTheHeader() {
    const update = function () { document.body.classList.toggle("scrolled", window.scrollY > 24); };
    window.addEventListener("scroll", update, { passive: true });
    update();
  }

  if (document.body.classList.contains("wears")) watchTheHeader();
  Object.assign(window.Rifty, {
    esc: esc, windowHtml: windowHtml, miniHtml: miniHtml, cardHtml: cardHtml, paintingHtml: paintingHtml, paint: paint
  });
})();
