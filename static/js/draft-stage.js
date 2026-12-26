// The upper half of the draft room, on the painting: the clock, the suggested pick with Lock in, news and the line-up.
// It only draws what the server has said and what you have just tapped. Load it after draft-admin.js.
(function () {
  "use strict";
  const Draft = window.Draft;
  const facts = Draft.facts, view = Draft.view, page = Draft.page;
  const $ = Draft.$, put = Draft.put, putRows = Draft.putRows, icon = Draft.icon, mini = Draft.mini, crest = Draft.crest;
  const name = Draft.name, shortName = Draft.shortName, esc = Rifty.esc;

  // ---------- The bar: whose turn, and how long ----------
  function barHtml() {
    if (facts.isOver()) return doneBar();
    const up = facts.up(), now = facts.phase(), last = facts.lastPick();
    let words = up === facts.me() ? "Your pick" : '<span class="up">' + esc(facts.who(up)) + "</span>'s pick";
    if (facts.helping()) words = "Picking for " + esc(facts.who(up));
    if (now === "closing" && !aBotIsUp()) words = "Time's up";
    return '<div class="bar-in"><div class="bar-1">' +
      '<button type="button" class="tool leave" data-do="leave" data-k="leave">' + icon("left") + "Leave</button>" +
      '<span class="bmark">' + $("mark").innerHTML + "</span>" +
      '<span class="where"><b>Pick ' + Draft.state.turn_no + " of " + Draft.state.order.length + "</b>" +
      "<small>" + (last ? esc(facts.shortLast(last)) : "The first pick") + "</small></span>" + adminButton() + "</div>" +
      '<div class="clock">' + crest(up, 40) + '<div class="turn"><h1>' + words + "</h1><p>" + underTheTurn(now) + "</p></div>" +
      timeHtml() + "</div>" + nextTurns() + "</div>";
  }

  function adminButton() {
    if (!page.commissioner) return "";
    return '<button type="button" class="tool admin" data-do="admin" data-k="admin" aria-label="Admin">' + icon("tools", 22) +
      '<span class="wide">Admin</span></button>';
  }

  // A bot in a practice draft picks after a moment. That is not a time that runs out, so it has no figures.
  function aBotIsUp() {
    return Boolean(facts.team(facts.up()).is_bot);
  }

  // draft.js writes the figures into it four times a second.
  function timeHtml() {
    let note = "";
    if (Draft.timeLeft() === null) note = "No clock";
    if (aBotIsUp()) note = "Bot";
    if (Draft.checking) note = "Checking";
    if (Draft.offline) note = "Reconnecting";
    if (Draft.state.status === "paused") note = "Paused";
    const figures = Draft.timeLeft() === null || aBotIsUp() ? "" : '<span data-time role="timer" aria-live="off"></span>';
    return '<div class="time' + (note && figures ? " noted" : "") + '">' + figures + (note ? "<small>" + note + "</small>" : "") + "</div>";
  }

  // On a phone this has one line, about 28 letters. More of it is cut off, see "1 the bar" in draft.css.
  function underTheTurn(now) {
    if (facts.helping()) return "Their own pick goes in at 0:00";
    if (facts.up() === facts.me()) return underMyTurn(now);
    if (facts.isEmpty(facts.up())) return "No manager. Auto-pick at 0:00";
    if (facts.isShort()) return "Away. Their list picks at 0:00";
    if (facts.me() === null) return "You're watching";
    const next = facts.nextTurn(facts.me(), Draft.state.turn_no), wait = next - Draft.state.turn_no;
    if (!next) return "Your team is full";
    return wait === 1 ? "You're next" : "You're in " + wait + " picks, at pick " + next;
  }

  function underMyTurn(now) {
    const pick = facts.serverPick();
    if (now === "held") return "Nothing goes in while it's paused";
    if (!pick) return "Nobody who is left fits your team";
    if (now === "closing" && Draft.tap && Draft.tap.status === "saving") return "Saving your change to " + shortName(Draft.tap.key);
    if (now === "closing") return shortName(pick.key) + " " + facts.isAre(pick.key) + " going in";
    if (Draft.timeLeft() === null) return "Take your time. Nothing goes in by itself";
    return "Auto-picks <b>" + shortName(pick.key) + '</b> <span class="nb">at 0:00</span>';
  }

  function nextTurns() {
    const first = Draft.state.turn_no, coming = Draft.state.order.slice(first - 1, first + 5);
    return '<ol class="upnext" aria-label="Next picks">' + coming.map(function (id, number) {
      return "<li" + (id === facts.me() ? ' class="mine"' : "") + ">" + crest(id, 24) + "<span>" + esc(facts.who(id)) +
        "</span><small>" + (number ? first + number : "Now") + "</small></li>";
    }).join("") + "</ol>";
  }

  function doneBar() {
    let title = "Draft complete";
    if (Draft.state.kind === "mock") title = "Practice over";
    if (Draft.state.status === "cancelled") title = "Draft cancelled";
    return '<div class="bar-in"><div class="bar-1"><a class="tool leave" href="' + esc(page.links.home) + '">' + icon("left") +
      'Back to the league</a><span class="where"></span>' + adminButton() + "</div>" +
      '<div class="clock"><div class="turn"><h1>' + title + "</h1><p>" + Draft.state.picks.length + " picks, " +
      Draft.state.slots.length + " rounds</p></div></div></div>";
  }

  // ---------- News: what has just happened, and what is wrong ----------
  function newsHtml() {
    let html = troubleHtml();
    if (Draft.state.kind === "mock" && facts.isOn() && !Draft.stopped) {
      const end = '<button type="button" class="btn" data-do="end-practice" data-k="end-practice">End it</button>';
      html += notice("", "players", "This is a practice draft. Nothing in it counts.", page.may_end ? end : "");
    }
    if (Draft.state.status === "lobby" || facts.isOver()) return html;
    if (Draft.state.status === "paused") {
      const resume = '<button type="button" class="btn" data-do="resume" data-k="resume">Resume</button>';
      html += notice("", "pause", esc(whyPaused()), page.commissioner ? resume : "");
    }
    if (facts.helping()) {
      html += notice("", "hand", "You're picking for " + esc(facts.who(facts.up())) + ". Everyone sees that it was you.",
        '<button type="button" class="btn" data-do="stop-helping" data-k="stop-helping">Stop</button>');
    }
    if (view.got && (facts.isAutomatic(view.got.source) || facts.myTurn() || !facts.nextOfMine())) html += gotHtml();
    if (tookIsNew()) {
      html += '<p class="took">' + icon("info", 18) + "<span><b>" + esc(facts.who(view.took.team)) + " took " + name(view.took.key) +
        "</b>, " + facts.ordinal(view.took.place + 1) + " on your list.</span></p>";
    }
    const line = newestOrder();
    return html + (line ? notice("", "info", esc(line.text), "") : "");
  }

  function troubleHtml() {
    if (Draft.stopped === "signed_out") {
      return notice("warn", "x", "You're signed out, so the room stands still.",
        '<a class="btn" href="' + esc(page.links.login) + '">Sign in</a>');
    }
    if (Draft.stopped === "gone") {
      return notice("warn", "x", "This practice draft was ended.", '<a class="btn" href="' + esc(page.address) + '">Go to the draft</a>');
    }
    let html = "";
    if (Draft.offline) {
      html = notice("warn", "offline", "Reconnecting. " + whileOffline(),
        '<button type="button" class="btn" data-do="try-now" data-k="try-now">Try now</button>');
    }
    if (view.warning && view.warning.until > Date.now()) html += notice("warn", "warn", esc(view.warning.text), "");
    return html;
  }

  function notice(kind, sign, words, button) {
    return '<div class="notice ' + kind + '">' + icon(sign, 18) + "<span>" + words + "</span>" + button + "</div>";
  }

  function whileOffline() {
    const pick = facts.me() !== null && facts.isOn() && !facts.helping() ? facts.serverPick() : null;
    if (Draft.state.status === "lobby" || !pick) return "What you see may be old.";
    if (facts.myTurn()) return "The clock keeps running.";
    return "If your turn comes meanwhile, your suggested pick goes in at 0:00 as normal.";
  }

  function whyPaused() {
    const line = Draft.state.feed.slice().reverse().find(function (one) {
      return ["pause", "undo", "stopped"].includes(one.kind);
    });
    return line ? line.text : "The draft is paused.";
  }

  // What the commissioner or the server did, for half a minute.
  function newestOrder() {
    const line = Draft.state.feed[Draft.state.feed.length - 1];
    const worth_it = ["resume", "more_time", "clock_changed", "turns_changed", "server_was_down", "assigned"];
    return line && worth_it.includes(line.kind) && Draft.serverTime() - line.at_ms < 30000 ? line : null;
  }

  function tookIsNew() {
    return view.took && !facts.helping() && Draft.state.turn_no - view.took.turn <= 2 &&
      !document.body.classList.contains("taken");
  }

  function gotHtml() {
    const auto = facts.isAutomatic(view.got.source), words = gotInWords();
    return '<div class="got' + (auto ? " auto" : "") + '">' + mini(view.got.key, 58) +
      "<div><b>" + esc(words[0]) + "</b><p>" + esc((words[1] + " " + facts.whatIsLeft()).trim()) + "</p></div>" +
      icon(auto ? "clock" : "check", 24) + "</div>";
  }

  // ["Time ran out. You got Calix", "They were 1st on your list."]
  function gotInWords() {
    const person = facts.person(view.got.key).name;
    if (view.got.source === "commissioner") return ["The commissioner picked " + person + " for you", ""];
    if (!facts.isAutomatic(view.got.source)) return ["You drafted " + person, ""];
    let why = {
      chosen: "They were the one you had selected.",
      queue: "They were the first on your list who fits.",
      auto: "They were the best projected who fits."
    }[view.got.source];
    if (view.got.lost) why = "Your change to " + facts.person(view.got.lost).name + " did not reach the server in time.";
    return ["Time ran out. You got " + person, why];
  }

  // ---------- The suggested pick: who, why, and the one button that takes them ----------
  function suggestionHtml() {
    const turn = facts.myTurn(), pick = turn ? facts.shownPick() : facts.serverPick();
    if (document.body.classList.contains("taken") && view.got) return takenHtml(pick);
    if (facts.me() === null && !turn) return watchingHtml();
    if (!turn && !facts.nextOfMine()) return fullHtml();
    if (!pick) return '<div class="sug-in"><div class="t"><p class="lab">Nobody fits</p><h2>Nobody who is left fits</h2>' +
      '<p>The commissioner has to look at it.</p></div></div>';
    const helped = facts.helping(), them = helped ? esc(facts.who(facts.up())) : "";
    const chosen = pick.by === "you", replaced = tookIsNew() && view.took.place === 0;
    let label = chosen ? "Your choice" : replaced ? "New suggestion" : "Suggested";
    if (helped) label = (chosen ? "Your choice for " : "Suggested for ") + them;
    if (turn && facts.phase() === "closing") label = "Going in now";
    if (!turn && !replaced) label += " for pick&nbsp;" + facts.nextOfMine();
    return '<div class="sug-in">' + holdHtml(pick.key) +
      '<div class="t"><p class="lab">' + label + (turn && !helped ? savedHtml(pick) : "") + "</p>" +
      '<h2><span class="sr named">' + name(pick.key) + ", </span>" + esc(whyThem(pick, replaced)) + "</h2>" +
      "<p>" + esc(aboutThem(pick)) + "</p>" + playsHtml(pick.key) + "</div>" +
      '<div class="sug-b">' + (turn ? lockButton(pick.key, "lock") : "") + changeButton(turn) + "</div></div>" +
      (turn ? notSavedHtml() + adviceHtml(pick) : "");
  }

  // The player is in the painting. This is the place in it to tap for more about them, and a pro team's badge.
  function holdHtml(key) {
    return '<button type="button" class="hold" data-do="about" data-key="' + key + '" data-k="hold" aria-label="' +
      name(key) + ', details">' +
      (facts.person(key).role === "Team" ? Rifty.windowHtml(facts.person(key).look) : "") + "</button>";
  }

  function playsHtml(key) {
    const person = facts.person(key);
    if (person.role === "Team") return '<p class="plays">Pro team</p>';
    const club = facts.clubOf(person);
    let badge = esc(person.pro_team);
    if (club) badge = '<span class="badge">' + Rifty.windowHtml(club.look) + '</span><span class="sr">' + esc(club.name) + "</span>";
    return '<p class="plays">' + facts.roleWord(person.role) + badge + "</p>";
  }

  function whyThem(pick, replaced) {
    const place = facts.helping() ? -1 : facts.liveList().indexOf(pick.key);
    if (pick.by === "list") return replaced ? "Now 1st on your list" : "1st on your list";
    if (pick.by === "best") return "Best projected who fits";
    return place > -1 ? facts.ordinal(place + 1) + " on your list" : facts.points(facts.person(pick.key).points) + " a game";
  }

  function aboutThem(pick) {
    const person = facts.person(pick.key), slot = facts.slotFor(facts.acting(), pick.key);
    const best = facts.free().find(function (key) { return facts.person(key).role === person.role; }) === pick.key;
    const on_list = facts.liveList().includes(pick.key);
    if (person.points !== null && (pick.by !== "you" || on_list) && !facts.helping()) {
      const projected = "Projected " + facts.points(person.points) + " a game";
      if (pick.by === "best") return projected + (Draft.myList().length ? ". Nobody left on your list fits." : ". Your list is empty.");
      return projected + (best ? ", the best " + facts.low(person.role) + " left." : ".");
    }
    if (!slot) return "";
    const supply = facts.supply(slot, facts.acting());
    return facts.othersNeed(supply.others, slot) + ", " + supply.left + " left.";
  }

  function savedHtml(pick) {
    if (Draft.lock) return ' <span class="sv">' + (Draft.lock.status === "sending" ? "Locking in" : "") + "</span>";
    if (Draft.tap) return Draft.tap.status === "saving" ? ' <span class="sv">Saving</span>' : "";
    return pick.by === "you" ? ' <span class="sv ok">' + icon("check", 18) + "Saved</span>" : "";
  }

  // Says what is true on the server, because that is what goes in at 0:00.
  function notSavedHtml() {
    const goes_in = facts.serverPick();
    let at_zero = "";
    if (goes_in && Draft.timeLeft() !== null) at_zero = " The server still has " + name(goes_in.key) + ", who goes in at 0:00.";
    if (Draft.lock && Draft.lock.status === "failed") {
      return '<p class="failed" role="alert"><b>Not locked in yet.</b> No answer came. ' + name(Draft.lock.key) +
        " is sent again as soon as there is a connection." + at_zero + "</p>";
    }
    if (Draft.tap && Draft.tap.status === "failed" && !facts.helping()) {
      return '<p class="failed" role="alert"><b>Not saved.</b>' + (Draft.tap.why ? " " + esc(Draft.tap.why) : "") +
        at_zero + "</p>";
    }
    return "";
  }

  function didNotGetThrough() {
    if (facts.helping()) return false;
    const tap_failed = Draft.tap && Draft.tap.status === "failed" && Draft.state.status === "running";
    return Boolean(tap_failed || (Draft.lock && Draft.lock.status === "failed"));
  }

  function lockButton(key, id) {
    if (didNotGetThrough()) return '<button type="button" class="btn main" data-do="try-now" data-k="' + id + '">Try again</button>';
    const sending = !facts.helping() && Draft.lock;
    const paused_for_me = !facts.canStillAct() && !(facts.helping() && Draft.state.status === "paused");
    // While it is on its way the button is only called disabled: really switched off, the keyboard would lose its place.
    return '<button type="button" class="btn main' + (sending ? " sending" : "") + '" data-do="lock" data-key="' + key +
      '" data-k="' + id + '"' + (paused_for_me && !sending ? " disabled" : "") +
      (sending || facts.tooSoon() ? ' aria-disabled="true"' : "") + ">" +
      (sending ? "Locking in" : (facts.helping() ? "Pick " : "Lock in ") + shortName(key)) + "</button>";
  }

  function changeButton(turn) {
    return '<button type="button" class="btn plain" data-do="change" data-k="change" aria-haspopup="dialog"' +
      (turn && !facts.canChoose() ? " disabled" : "") + ">Change</button>";
  }

  // One line when waiting would cost more in another role. It selects them, and Lock in still takes whoever is shown.
  function adviceHtml(pick) {
    if (pick.by === "you" || !facts.canStillAct() || facts.phase() === "closing") return "";
    const id = facts.acting(), role = facts.person(pick.key).role;
    const places = facts.openSlots(id).filter(function (slot) { return slot.roles.length === 1; })
      .map(function (slot) { return { slot: slot, supply: facts.supply(slot, id) }; })
      .filter(function (one) { return one.supply.cost > 0.05; })
      .sort(function (a, b) { return b.supply.cost - a.supply.cost; });
    if (!places.length || places[0].slot.roles[0] === role) return "";
    const wanted = function (key) { return facts.person(key).role === places[0].slot.roles[0] && facts.fits(key); };
    const other = (facts.helping() ? null : facts.liveList().find(wanted)) || facts.free().find(wanted);
    if (!other) return "";
    return '<button type="button" class="risk" data-do="select" data-key="' + other + '" data-k="risk">' + mini(other, 52) +
      "<span><b>" + name(other) + " may not last</b><small>" +
      facts.othersNeed(places[0].supply.others, places[0].slot) + '<span class="sr">. Select them instead</span></small>' +
        '</span>' + icon("right", 20) + "</button>";
  }

  // Straight after a pick: the painting shows who is yours, and the next suggestion waits in one line under it.
  function takenHtml(next) {
    const slot = facts.roleWord(view.got.slot);
    return '<div class="sug-in">' + holdHtml(view.got.key) + flakesHtml() + '</div><div class="gotp"><p class="lab">Pick ' +
      view.got.turn + ", " + esc(slot.toLowerCase()) + "</p><h2>" + shortName(view.got.key) + " " +
      facts.isAre(view.got.key) + " yours</h2><p>" + esc(facts.whatIsLeft()) + "</p></div>" +
      (next && facts.nextOfMine() ? '<div class="nextup">' + mini(next.key, 58) + "<p><small>Your suggested pick at " +
        facts.nextOfMine() + "</small><b>" + name(next.key) + "</b></p>" + changeButton(false) + "</div>" : "");
  }

  // Flakes of the card's own metal. The numbers are where each one lies, and how it is turned.
  function flakesHtml() {
    const places = [[7, 12, 20], [22, 5, -32], [31, 24, 70], [12, 44, -18], [18, 66, 44], [47, 9, 12], [58, 20, -50],
      [66, 4, 34], [79, 13, -14], [90, 24, 58], [94, 48, -40], [88, 70, 16], [40, 58, -62], [5, 82, 28]];
    return '<span class="flakes" aria-hidden="true">' + places.map(function (place) {
      return '<i data-vars="--left:' + place[0] + "%;--top:" + place[1] + "%;--turn:" + place[2] + 'deg"></i>';
    }).join("") + "</span>";
  }

  // Somebody without a team in this draft sees whoever went last.
  function watchingHtml() {
    const last = facts.lastPick();
    if (!last) return '<div class="sug-in"><div class="t"><p class="lab">The first pick</p><h2>' +
      esc(facts.who(facts.up())) + " starts</h2></div></div>";
    const key = Draft.keyOf(last.item);
    return '<div class="sug-in">' + holdHtml(key) + '<div class="t"><p class="lab">Pick ' + last.turn + '</p><h2>' +
      '<span class="sr named">' + name(key) + ", </span>" + esc(facts.who(last.team)) + "'s pick</h2>" + playsHtml(key) + "</div>" +
      "</div>";
  }

  function fullHtml() {
    const left = Draft.state.order.length - Draft.state.turn_no + 1, first = Draft.keyOf(facts.picksOf(facts.me())[0].item);
    return '<div class="sug-in">' + holdHtml(paintedKey() || first) + '<div class="t"><p class="lab">Your team is full</p>' +
      '<h2>You\'re done</h2><p>' + (left === 1 ? "One more pick" : left + " more picks") + " and the draft is over.</p>" +
      "</div></div>";
  }

  // The same again, small, once you have scrolled past it on a phone.
  function dockHtml() {
    const pick = facts.isOn() && facts.myTurn() ? facts.shownPick() : null;
    if (!pick) return "";
    let words = (pick.by === "you" ? "Your choice" : "Suggested") + (facts.helping() ? "" : savedHtml(pick));
    if (didNotGetThrough()) words = '<span class="fail">Not saved</span>';
    return mini(pick.key, 52) + '<div class="t"><b>' + name(pick.key) + "</b><small>" + words + "</small></div>" +
      lockButton(pick.key, "lock2");
  }

  // ---------- The line-up so far ----------
  function drawLineup() {
    const id = facts.acting();
    $("lineup").hidden = id === null || !facts.isOn();
    if ($("lineup").hidden) return;
    const slots = Draft.state.slots, line_up = Draft.state.line_ups[id], picks = facts.picksOf(id);
    const pick = facts.myTurn() ? facts.shownPick() : facts.serverPick();
    const next = pick && facts.slotFor(id, pick.key);
    const title = id === facts.me() ? "My line-up" : esc(facts.who(id)) + "'s line-up";
    put("lineup-head", "<h2>" + title + "</h2><span>" + picks.length + " of " + slots.length + " picked</span>");
    $("lineup-cards").dataset.places = slots.length;
    putRows("lineup-cards", slots.map(function (slot, number) {
      const key = Draft.keyOf(line_up[number].item);
      return { key: slot.slot, html: key ? cardHtml(slot, key, picks) : emptyHtml(slot, id, next, pick) };
    }));
    // The card that is flying into its place comes into sight when it lands, see land().
    Array.from($("lineup-cards").children).forEach(function (place) {
      place.classList.toggle("await", place.dataset.row === view.flying);
    });
  }

  function cardHtml(slot, key, picks) {
    const pick = picks.find(function (one) { return Draft.keyOf(one.item) === key; });
    // "Player 1" says nothing about them, so such a place shows the role they play.
    const word = slot.slot.startsWith("Player ") ? facts.roleWord(facts.person(key).role) : facts.placeWord(slot);
    const note = (word === "Pro team" ? "Team" : word) + (Draft.narrow.matches ? "" : ", pick " + pick.turn);
    return "<li" + (view.got && view.got.key === key ? ' class="fresh"' : "") + ">" +
      Rifty.cardHtml(facts.person(key).look, { thin: true, note: note }) + "</li>";
  }

  function emptyHtml(slot, id, next, pick) {
    const place = "<b>" + facts.placeWord(slot) + "</b><small>";
    if (next && next.slot === slot.slot) {
      return '<li class="empty-slot next">' + place + shortName(pick.key) + " goes here</small></li>";
    }
    const supply = facts.supply(slot, id);
    let need = "";
    if (!Draft.narrow.matches) {
      need = supply.others ? ", " + supply.others + (supply.others === 1 ? " other needs one" : " others need one") : ", nobody else needs one";
    }
    return '<li class="empty-slot">' + place + supply.left + " left" + need + "</small></li>";
  }

  // ---------- The painting ----------
  // The room lies on the painting of whoever you are about to pick, and wears its colours. Just after your pick it stays
  // on them, and after the draft on your first pick. blueprints/_draft_page.py opens the page in the same way.
  let painted = page.painted, painted_with_name = true;

  function paintedKey() {
    if (Draft.state.status === "lobby") return null;
    const mine = facts.me() === null ? [] : facts.picksOf(facts.me()).map(function (pick) { return Draft.keyOf(pick.item); });
    const last = facts.lastPick(), somebody = last ? Draft.keyOf(last.item) : Draft.best_first[0];
    if (facts.isOver()) return mine.find(function (key) { return key.startsWith("player:"); }) || mine[0] || somebody;
    if (document.body.classList.contains("taken") && view.got) return view.got.key;
    const pick = facts.myTurn() ? facts.shownPick() : facts.nextOfMine() ? facts.serverPick() : null;
    return pick ? pick.key : mine[mine.length - 1] || somebody;
  }

  function paint() {
    const key = paintedKey(), with_name = !facts.isOver();
    if (!key || (key === painted && with_name === painted_with_name)) return;
    if (!$("paint")) {                                    // the draft has started while we were in the lobby
      const box = document.createElement("div");
      box.id = "paint";
      document.body.prepend(box);
      document.body.classList.replace("dusk", "wears");
    }
    const look = facts.person(key).look;
    Rifty.paint($("paint"), look, page.moods[look.mood], with_name);
    painted = key;
    painted_with_name = with_name;
  }

  Draft.stage = {
    barHtml: barHtml, newsHtml: newsHtml, suggestionHtml: suggestionHtml, dockHtml: dockHtml, drawLineup: drawLineup,
    paint: paint, whyThem: whyThem, whyPaused: whyPaused, tookIsNew: tookIsNew, gotInWords: gotInWords
  };
})();
