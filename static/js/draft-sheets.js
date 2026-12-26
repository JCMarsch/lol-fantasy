// Tools for drawing the draft room: filling one box, lists that change row by row, windows, sound, and what a screen
// reader is told. Load it after draft-facts.js.
(function () {
  "use strict";
  const Draft = window.Draft;
  const page = Draft.page;
  const $ = function (id) { return document.getElementById(id); };

  // What is only on this screen, and what none of it changes on the server
  const view = {
    tab: Draft.state.status === "complete" ? "board" : "players",
    filter: "fit",                                        // whom the list of players shows: "fit", "all" or a role
    search: "",
    got: null,                                            // my newest pick, for a few seconds: {key, turn, source, slot, lost}
    sheet_opened: 0,                                      // when the window that is open was opened
    took: null,                                           // somebody has just taken one from my list: {key, team, place, turn}
    turn_began: 0,                                        // when my turn began, for a finger that was on its way already
    flying: "",                                           // the place in the line-up that a card is flying to
    keyboard_next: [],                                    // the buttons to go on with, if the one just pressed goes away
    warning: null                                         // why something was refused: {text, until}
  };
  const narrow = window.matchMedia("(max-width: 739px), (max-height: 480px) and (max-width: 960px)");     // as in draft.css

  // ---------- Small pictures and names ----------
  // The icons are one file, and a browser asks for it again whenever something is drawn. Without a signal they would all
  // go missing, so the page keeps a copy of the file in itself and uses that. The pieces of the crests are such a file too.
  let icons = page.icons, crests = page.crests;

  async function keepACopy(address) {
    try {
      const answer = await fetch(address);
      if (!answer.ok) return false;
      const box = document.createElement("div");
      box.hidden = true;
      box.innerHTML = await answer.text();
      document.body.append(box);
      return true;
    } catch (problem) { return false; }                   // then they come from the file, as on every other page
  }
  keepACopy(page.icons).then(function (done) { if (done) icons = ""; });
  keepACopy(page.crests.pieces).then(function (done) { if (done) crests = Object.assign({}, crests, { pieces: "" }); });

  function icon(name, size) {
    size = size || 20;
    return '<svg class="i" width="' + size + '" height="' + size + '" viewBox="0 0 24 24" aria-hidden="true"><use href="' +
      icons + "#i-" + name + '"/></svg>';
  }

  // The crest of a fantasy team. static/js/crest.js draws it, the same as crest() in helpers.py.
  function crest(id, size) {
    return Rifty.crest(Draft.facts.team(id).kit, size, { icons: icons, shield: page.shield, crests: crests });
  }

  function mini(key, width) {
    return Rifty.miniHtml(Draft.facts.person(key).look, { width: width });
  }

  function name(key) {
    return Rifty.esc(Draft.facts.person(key).name);
  }

  function shortName(key) {                               // for a button or a card: a pro team's short one
    return Rifty.esc(Draft.facts.person(key).look.name);
  }

  // ---------- Filling a box ----------
  // Only if something is different, so pictures don't blink and a finger never lands on a button that has just been
  // replaced. Whoever was on a button with data-k is put back on the new one of that name.
  function put(id, html) {
    const box = $(id);
    if (box.drawn === html) return;
    const back = focusInside(box);
    box.drawn = html;
    box.innerHTML = html;
    Rifty.applyVars(box);
    back();
  }

  function focusInside(box) {
    const focused = document.activeElement;
    const name = focused && box.contains(focused) && focused.dataset.k;
    return function () {
      const again = name && box.querySelector('[data-k="' + name + '"]');
      if (again && document.activeElement !== again) again.focus({ preventScroll: true });
    };
  }

  // The same for a long list. rows: [{key, html}], where html is one element. A row that is the same stays as it is.
  function putRows(id, rows) {
    const box = $(id), back = focusInside(box), old = {};
    Array.from(box.children).forEach(function (element) { old[element.dataset.row] = element; });
    rows.forEach(function (row, number) {
      let element = old[row.key];
      if (!element || element.drawn !== row.html) {
        const holder = document.createElement("template");
        holder.innerHTML = row.html;
        Rifty.applyVars(holder.content);
        element = holder.content.firstElementChild;
        element.dataset.row = row.key;
        element.drawn = row.html;
        if (old[row.key]) old[row.key].replaceWith(element);
      }
      if (box.children[number] !== element) box.insertBefore(element, box.children[number] || null);
    });
    while (box.children.length > rows.length) box.lastElementChild.remove();
    back();
  }

  // Is the keyboard on nothing? Also true for a button in a window that has just closed: the browser takes the keyboard
  // away from there only a moment later.
  function keyboardIsLost() {
    const focused = document.activeElement;
    return !focused || focused === document.body || !focused.getClientRects().length;
  }

  // The button you have just pressed may be gone or switched off now, and then the keyboard would start again at the top
  // of the page. names: where it may go instead, best first. If none of them is there it goes to Change. Never to
  // Lock in by itself: a second Enter would draft somebody.
  function keepTheKeyboard(names) {
    if (!keyboardIsLost()) return;
    const buttons = names.concat("change").map(function (name) {
      return Array.from(document.querySelectorAll('[data-k="' + name + '"]')).find(function (button) {
        return button.offsetParent && !button.disabled;
      });
    }).filter(Boolean);
    (buttons[0] || $("main")).focus({ preventScroll: true });
  }

  // ---------- Windows ----------
  // One window for everything. draw() gives {title, html} and is asked again after every change, so the window tells the
  // truth too. If it gives null, the reason for the window has gone and it closes. after() may fill a part of it, for
  // example a list under a search box, so that the box itself stays.
  const sheet = $("sheet");
  let draw_sheet = null, opened_by = "";

  function openSheet(draw) {
    draw_sheet = draw;
    view.sheet_opened = Date.now();
    $("sheet-body").drawn = null;
    redrawSheet();
    if (!draw_sheet) return;
    if (!sheet.open) {
      opened_by = document.activeElement.dataset.k || "";
      sheet.showModal();
    }
    sheet.scrollTop = 0;
  }

  function closeSheet() {
    if (sheet.open) sheet.close();
  }

  function redrawSheet() {
    if (!draw_sheet) return;
    const content = draw_sheet();
    if (!content) {
      draw_sheet = null;
      closeSheet();
      return;
    }
    $("sheet-title").textContent = content.title;
    put("sheet-turn", yourTurnHtml());
    put("sheet-body", content.html);
    if (content.after) content.after();
  }
  sheet.addEventListener("close", function () {
    if (sheet.open) return;                              // the browser says it late, and it has been opened again since
    draw_sheet = null;
    keepTheKeyboard([opened_by]);
  });

  // Your turn has begun while a window was open, and it covers the clock.
  function yourTurnHtml() {
    const facts = Draft.facts;
    if (!facts.isOn() || !facts.myTurn() || facts.helping() || view.turn_began < view.sheet_opened) return "";
    return '<div class="notice"><span><b>It\'s your pick</b> <span data-time></span></span>' +
      '<button type="button" class="btn main" data-do="to-my-pick" data-k="to-my-pick">Go to it</button></div>';
  }

  // ---------- For screen readers ----------
  // say() waits until the reader has finished, shout() does not. The short wait makes it read the same words again.
  // While a window is open a reader hears nothing from behind it, so the window has a box of its own.
  function speak(id, words) {
    $(id).textContent = $("sheet-say").textContent = "";
    setTimeout(function () { $(sheet.open ? "sheet-say" : id).textContent = words; }, 60);
  }

  function say(words) { speak("say", words); }
  function shout(words) { speak("shout", words); }

  // ---------- Sound ----------
  // Off until somebody switches it on. A browser only lets a page make a sound after a tap, so the first tap in the room
  // wakes it up again after a reload.
  let audio = null;

  function soundIsOn() {
    try { return localStorage.getItem("draft-sound") === "on"; } catch (problem) { return false; }
  }

  function setSound(on) {
    try { localStorage.setItem("draft-sound", on ? "on" : "off"); } catch (problem) { /* a private window: only for now */ }
    if (on) {
      wakeSound();
      play();
    }
  }

  function wakeSound() {
    const Audio = window.AudioContext || window.webkitAudioContext;
    if (!Audio) return;
    audio = audio || new Audio();
    if (audio.state === "suspended") audio.resume();
  }
  document.addEventListener("click", function () { if (soundIsOn()) wakeSound(); });

  function play() {                                       // two short notes, the second one higher
    if (!audio) return;
    [[0, 660], [0.18, 880]].forEach(function (note) {
      const tone = audio.createOscillator(), loudness = audio.createGain(), start = audio.currentTime + note[0];
      tone.frequency.value = note[1];
      loudness.gain.setValueAtTime(0.25, start);
      loudness.gain.exponentialRampToValueAtTime(0.001, start + 0.35);
      tone.connect(loudness).connect(audio.destination);
      tone.start(start);
      tone.stop(start + 0.4);
    });
  }

  function yourTurnSignal() {
    if (!soundIsOn()) return;
    play();
    if (navigator.vibrate) navigator.vibrate([200, 100, 200]);
  }

  Object.assign(Draft, {
    $: $, view: view, narrow: narrow, name: name, shortName: shortName, icon: icon, crest: crest, mini: mini, put: put,
      putRows: putRows, keyboardIsLost: keyboardIsLost, keepTheKeyboard: keepTheKeyboard,
      openSheet: openSheet, closeSheet: closeSheet,
    redrawSheet: redrawSheet, say: say, shout: shout, soundIsOn: soundIsOn, setSound: setSound,
      yourTurnSignal: yourTurnSignal
  });
})();
