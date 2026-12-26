// The draft room itself: what happens when something new comes from the server, when it is drawn, and what the buttons do.
// Load it last. The rules it shows, in short:
//   Selecting a player drafts nobody. Only Lock in does, or the end of the time.
//   At 0:00 the suggested pick goes in: whoever you selected, else the first on your list who fits, else the best projected.
(function () {
  "use strict";
  const Draft = window.Draft;
  const facts = Draft.facts, view = Draft.view, page = Draft.page;
  const $ = Draft.$, put = Draft.put, stage = Draft.stage, panes = Draft.panes;

  // ---------- Four times a second ----------
  let drawn_phase = "", warned_at = 0;

  function tick() {
    const left = Draft.timeLeft();
    const words = Draft.state.status === "lobby" ? Draft.countdown() : left === null ? "" : facts.minutes(left);
    document.querySelectorAll("[data-time]").forEach(function (box) {
      if (box.textContent !== words) box.textContent = words;
    });
    const now = facts.phase() + facts.canStillAct() + facts.tooSoon() + (view.warning && view.warning.until < Date.now());
    if (now !== drawn_phase) {
      drawn_phase = now;
      draw();
    }
    if (Draft.state.status === "running" && facts.myTurn() && !facts.helping() && left !== null) warnBeforeTheEnd(left);
  }

  // Only twice in a turn, so that a screen reader is not kept talking.
  function warnBeforeTheEnd(left) {
    const full = Draft.state.pick_seconds * 1000, pick = facts.serverPick();
    [30000, 10000].forEach(function (moment) {
      const id = Draft.state.turn_no + ":" + moment;
      if (left > moment || left < moment - 2000 || full < moment * 1.5 || warned_at === id || !pick) return;
      warned_at = id;
      Draft.shout(moment / 1000 + " seconds left. " + facts.person(pick.key).name + " goes in at zero.");
    });
  }

  // ---------- Something new from the server ----------
  Draft.on("news", function (before, after) {
    if (before.status === "lobby" && after.status !== "lobby") Draft.fetchPeople();
    if (before.status !== "complete" && after.status === "complete") finished();
    if (after.status === "lobby") return;
    if (after.turn_no < before.turn_no) Draft.moment.forget();
    const me = facts.me(), fresh = after.picks.slice(before.picks.length);
    const mine = fresh.filter(function (pick) { return pick.team === me; }).pop();
    lookForTheTaken(before, fresh, me);
    if (mine) Draft.moment.celebrate(mine, Draft.lost && Draft.lost.turn === mine.turn ? Draft.lost : null);
    if (!facts.isOn()) return;
    const turn_changed = before.turn_no !== after.turn_no || before.status !== "running";
    if (facts.up() === me && after.status === "running" && turn_changed) myTurnBegins();
    else if (fresh.length && !mine) sayWhoWasTaken(fresh[fresh.length - 1]);
    if (before.status === "running" && after.status === "paused") Draft.say(stage.whyPaused());
  });

  function sayWhoWasTaken(pick) {
    const on_my_list = stage.tookIsNew() ? " They were " + facts.ordinal(view.took.place + 1) + " on your list." : "";
    Draft.say(facts.shortLast(pick) + "." + on_my_list);
  }

  function myTurnBegins() {
    const pick = facts.serverPick();
    document.body.classList.remove("taken");
    view.turn_began = Date.now();
    warned_at = 0;
    Draft.yourTurnSignal();
    if (pick) Draft.shout("Your pick. Suggested: " + facts.person(pick.key).name + ", " + stage.whyThem(pick, false) +
      ". You need " + facts.placesInWords(facts.openSlots(facts.me())) + ".");
  }

  // Somebody from my list is gone. Only the one who stood highest is worth a line.
  function lookForTheTaken(before, fresh, me) {
    const listed = (before.queue || []).filter(function (entry) { return !entry.problem; })
      .map(function (entry) { return Draft.keyOf(entry.item); });
    let highest = null;
    fresh.forEach(function (pick) {
      const key = Draft.keyOf(pick.item), place = listed.indexOf(key);
      if (pick.team === me || place < 0 || (highest && highest.place < place)) return;
      highest = { key: key, team: pick.team, place: place, turn: pick.turn };
    });
    if (highest) view.took = highest;
  }

  function finished() {
    view.tab = "board";
    Draft.moment.forget();
    window.scrollTo(0, 0);
    Draft.shout("The draft is over.");
  }

  Draft.on("trouble", function (words) {
    view.warning = { text: words, until: Date.now() + 12000 };
    Draft.shout(words);
    draw();
  });

  Draft.on("saved", function (key) {
    Draft.say(facts.person(key).name + " is saved as your choice. Nobody is drafted yet.");
  });

  // ---------- Drawing everything ----------
  function draw() {
    const on_a_button = !Draft.keyboardIsLost();
    const lobby = Draft.state.status === "lobby", over = facts.isOver();
    document.body.classList.toggle("done", over);
    $("room").classList.toggle("lobby", lobby);
    $("room").classList.toggle("watching", facts.me() === null);
    $("lobby").hidden = !lobby;
    ["panes", "tabs"].forEach(function (id) { $(id).hidden = lobby; });
    $("suggestion").hidden = lobby || over;
    $("end").hidden = !over;
    if (lobby) {
      Draft.drawLobby();
    } else {
      put("bar", stage.barHtml());
      panes.drawTabs();
      panes.drawBoard();
      panes.drawTeam();
      if (over) put("end", Draft.moment.endHtml());
      else drawRoom();
      document.title = titleInWords() + " | " + page.league;
    }
    stage.drawLineup();
    put("news", stage.newsHtml());
    put("dock", over || lobby ? "" : stage.dockHtml());
    if (!lobby) stage.paint();
    const bar = $("bar"), mine = facts.isOn() && facts.myTurn();
    bar.className = "bar" + (mine ? " mine" : "") + (mine && ["low", "closing"].includes(facts.phase()) ? " low" : "");
    Draft.redrawSheet();
    if (on_a_button && !$("sheet").open) Draft.keepTheKeyboard(view.keyboard_next);
    view.keyboard_next = [];
    tick();
    watchTheScroll();
  }

  function drawRoom() {
    const box = $("suggestion");
    box.className = "sug" + (facts.myTurn() ? " turn" : "") + (document.body.classList.contains("taken") ? " taken" : "");
    put("suggestion", stage.suggestionHtml());
    panes.drawChips();
    panes.drawPool();
    if (facts.me() !== null) panes.drawList();
  }

  function titleInWords() {
    if (facts.isOver()) return "Draft complete";
    if (Draft.offline) return "Reconnecting";
    const pick = facts.serverPick();
    if (facts.up() === facts.me()) return "Your pick" + (pick ? ": " + facts.person(pick.key).name + " suggested" : "");
    return facts.who(facts.up()) + " is picking";
  }

  // ---------- Scrolling and the keyboard of a phone ----------
  // Words come up behind the bar once you scroll, so it needs a ground. And once the big Lock in is out of sight, the
  // small one takes over at the foot.
  // Somebody with very large letters has a bar that is taller than its place, and that needs a ground at once.
  function watchTheScroll() {
    document.body.classList.toggle("scrolled", window.scrollY > 24 || (Draft.state.status !== "lobby" && $("bar").offsetHeight > 125));
    const buttons = $("suggestion").querySelector(".sug-b");
    const past = buttons && $("dock").innerHTML &&
      buttons.getBoundingClientRect().top < $("bar").getBoundingClientRect().bottom;
    $("room").classList.toggle("past", Boolean(past));
  }
  window.addEventListener("scroll", watchTheScroll, { passive: true });
  window.addEventListener("resize", watchTheScroll);
  new ResizeObserver(watchTheScroll).observe($("bar"));        // larger letters are no "resize"

  // The keyboard covers the foot of the page. Then the tabs go away and Lock in stands right above it.
  function watchTheKeyboard() {
    const seen = window.visualViewport, covered = window.innerHeight - seen.height - seen.offsetTop;
    const typing = covered > 120;
    document.body.classList.toggle("typing", typing);
    document.body.style.setProperty("--keyboard", (typing ? covered : 0) + "px");
  }
  if (window.visualViewport) {
    window.visualViewport.addEventListener("resize", watchTheKeyboard);
    window.visualViewport.addEventListener("scroll", watchTheKeyboard);
  }

  // ---------- What the buttons do ----------
  function select(key) {
    if (facts.helping()) facts.helping().key = key;
    else if (facts.myTurn()) Draft.choose(key);
    Draft.closeSheet();
    draw();
    if (facts.helping()) Draft.say(facts.person(key).name + " is selected for " + facts.who(facts.up()) + ".");
  }

  function showTab(wanted) {
    view.tab = wanted;
    draw();
    const bar = $("bar").offsetHeight, top = $("panes").getBoundingClientRect().top + window.scrollY - bar;
    if (Draft.narrow.matches) window.scrollTo(0, Math.max(0, top));
  }

  function leaveNow() {
    location.href = page.draft ? page.address : page.links.home;
  }

  Object.assign(Draft.actions, {
    lock: function (button) {
      if (facts.tooSoon() || button.classList.contains("sending")) return;
      if (facts.helping()) Draft.pickForThem(button.dataset.key);
      else Draft.lockIn(button.dataset.key);
    },
    select: function (button) { select(button.dataset.key); },
    change: function () { Draft.openSheet(Draft.windows.change()); },
    about: function (button) { Draft.openSheet(Draft.windows.about(button.dataset.key)); },
    cell: function (button) {
      const pick = Draft.state.picks[Number(button.dataset.turn) - 1];
      if (page.commissioner && facts.isOn()) Draft.actions["undo-to"](button);
      else Draft.openSheet(Draft.windows.about(Draft.keyOf(pick.item)));
    },
    "how-list": function () { Draft.openSheet(Draft.windows.howList); },
    "to-my-pick": function () {
      Draft.closeSheet();
      window.scrollTo(0, 0);
      $("suggestion").querySelector('[data-k="change"]').focus({ preventScroll: true });
    },
    "try-now": function () { Draft.tryNow(); },
    share: Draft.moment.share,
    leave: function () { Draft.openSheet(Draft.windows.leave); },
    go: leaveNow,
    "go-for-good": async function () { if (await Draft.command("/autopick", { on: true })) leaveNow(); },
    browse: function () {
      Draft.closeSheet();
      view.filter = "fit";
      showTab("players");
      const first = $("pool").querySelector("button");
      if (first) first.focus({ preventScroll: true });
    },
    filter: function (button) {
      view.filter = button.dataset.filter;
      draw();
      $("pool").scrollTop = 0;
    },
    tab: function (button) { showTab(button.dataset.tab); },
    find: function (button) {
      const open = $("tools").classList.toggle("finding");
      button.setAttribute("aria-expanded", open);
      if (open) $("find").focus();
      else {
        $("find").value = view.search = "";
        draw();
      }
    }
  });

  document.addEventListener("click", function (event) {
    const button = event.target.closest("[data-do]");
    if (button && Draft.actions[button.dataset.do]) Draft.actions[button.dataset.do](button);
  });

  document.addEventListener("input", function (event) {
    if (event.target.id !== "find") return;
    view.search = event.target.value;
    panes.drawPool();
  });

  document.addEventListener("change", async function (event) {
    const box = event.target.closest("[data-switch]");
    if (!box) return;
    if (box.dataset.switch === "sound") {
      Draft.setSound(box.checked);
      draw();
      return;
    }
    const wanted = box.checked;
    const answer = box.dataset.switch === "autopick" ? await Draft.command("/autopick", { on: wanted })
      : await Draft.command("/admin/autopick", { team: Number(box.dataset.team), on: wanted });
    if (!answer) box.checked = !wanted;                   // it was not done, so it must not look as if it was
  });

  Object.assign(Draft, { draw: draw, tick: tick, showTab: showTab });
  Draft.on("change", draw);
  Draft.narrow.addEventListener("change", draw);
  draw();
  setInterval(tick, 250);
  Draft.start();
})();
