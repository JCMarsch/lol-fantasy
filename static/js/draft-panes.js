// The lower half of the draft room: the players who are left, my list, my team and the board. On a phone they are four
// tabs, on a wide screen they stand beside each other. Load it after draft-stage.js.
(function () {
  "use strict";
  const Draft = window.Draft;
  const facts = Draft.facts, view = Draft.view, page = Draft.page;
  const $ = Draft.$, put = Draft.put, putRows = Draft.putRows, icon = Draft.icon, mini = Draft.mini, crest = Draft.crest;
  const name = Draft.name, shortName = Draft.shortName, esc = Rifty.esc;

  const ROLES = ["Top", "Jungle", "Mid", "ADC", "Support", "Team"];

  // ---------- The players who are left ----------
  function drawChips() {
    const id = facts.acting(), left = {};                 // {"Mid": how many mids are left}
    facts.free().forEach(function (key) { left[facts.person(key).role] = (left[facts.person(key).role] || 0) + 1; });
    const fits = function (role) {
      return facts.free().some(function (key) { return facts.person(key).role === role && facts.fits(key); });
    };
    const roles = ROLES.filter(function (role) { return left[role] && (id === null || fits(role)); });
    if (id === null && view.filter === "fit") view.filter = "all";
    if (!["fit", "all"].includes(view.filter) && !roles.includes(view.filter)) view.filter = "fit";

    const chip = function (what, words) {
      return '<button type="button" data-do="filter" data-filter="' + what + '" data-k="f-' + what + '" aria-pressed="' +
        (view.filter === what) + '">' + words + "</button>";
    };
    let html = id === null ? "" : chip("fit", facts.helping() ? "Fits " + esc(facts.who(id)) : "Fits my team");
    roles.forEach(function (role) { html += chip(role, facts.roleWord(role) + " <span>" + left[role] + "</span>"); });
    const scrolled = $("chips").scrollLeft;
    put("chips", html + chip("all", "All"));
    $("chips").scrollLeft = scrolled;
  }

  function drawPool() {
    put("pool-head", "<span>" + (facts.myTurn() ? "Select to change your pick" : "Tap a name for details") +
      '</span><span>In their role</span><span>Per game</span><span></span>');
    const free = facts.free(), id = facts.acting(), text = view.search.trim();
    const shown = free.filter(function (key) {
      if (text && !Draft.matches(facts.person(key), text)) return false;
      return view.filter === "all" || (view.filter === "fit" ? facts.fits(key) : facts.person(key).role === view.filter);
    });
    let rows = [];
    if (!shown.length) {
      rows = [{ key: "none", html: nobodyHtml(text) }];
    } else if (text || !["fit", "all"].includes(view.filter)) {
      rows = shown.map(function (key) { return playerRow(key, text ? "found" : ""); });
    } else {
      rows = groups(shown, id);
    }
    putRows("pool", rows);
  }

  function nobodyHtml(text) {
    let title = "Nobody left here", words = "Choose another role.";
    if (text) {
      title = 'Nobody called "' + esc(text) + '" is left';
      words = view.filter === "all" ? "Check the spelling." : "Check the spelling, or choose All.";
    }
    return '<li class="empty"><b>' + title + "</b><p>" + words + "</p></li>";
  }

  // Your own list first, with the suggested one on top. Then by role, the one where waiting would cost most first.
  function groups(shown, id) {
    const top = facts.usualPick(), list = facts.helping() || id === null ? [] : facts.liveList();
    const own = view.filter === "fit" && top ? [top].concat(list.filter(function (key) { return key !== top; })) : [];
    let rows = [];
    if (own.length) {
      if (list.length) rows.push(headRow("own", "Your list", "<span>Best first. Your order, not ours</span><span>Per game</span>"));
      else rows.push(headRow("own", "Suggested", "<span>Best projected who fits</span><span>Per game</span>"));
      rows = rows.concat(own.map(function (key) { return playerRow(key, "own"); }));
    }
    const rest = shown.filter(function (key) { return !own.includes(key); });
    const places = id === null ? [] : facts.openSlots(id).filter(function (slot) { return slot.roles.length === 1; });
    const urgent = places.map(function (slot) {
      return { slot: slot, role: slot.roles[0], supply: facts.supply(slot, id) };
    }).sort(function (a, b) { return (b.supply.cost || 0) - (a.supply.cost || 0); });
    const roles = urgent.map(function (one) { return one.role; });
    ROLES.forEach(function (role) { if (!roles.includes(role)) roles.push(role); });
    roles.forEach(function (role) {
      const people = rest.filter(function (key) { return facts.person(key).role === role; });
      if (!people.length) return;
      const place = urgent.find(function (one) { return one.role === role; });
      const words = place ? place.supply.left + " left. " + facts.othersNeed(place.supply.others, place.slot)
        : people.length + " left";
      rows.push(headRow(role, facts.roleWord(role), words));
      rows = rows.concat(people.map(function (key) { return playerRow(key, ""); }));
    });
    return rows;
  }

  function headRow(key, title, words) {
    return { key: "head-" + key, html: '<li class="ghead"><h3>' + title + "</h3><p>" + words + "</p></li>" };
  }

  function placeInRole(key) {                              // "1st of 9", among those who are left
    const same = facts.free().filter(function (one) { return facts.person(one).role === facts.person(key).role; });
    return facts.ordinal(same.indexOf(key) + 1) + " of " + same.length;
  }

  // One button in a row, and always the one you need now: Select on your turn, else Add to my list.
  // where: "own" for a row among your list, "found" for one from the search, "" under the name of its role.
  function playerRow(key, where) {
    const person = facts.person(key), pick = facts.myTurn() ? facts.shownPick() : facts.serverPick();
    const why_not = facts.whyNot(key), first = Boolean(pick) && pick.key === key && facts.acting() !== null;
    const place = facts.helping() ? -1 : facts.liveList().indexOf(key);
    let words = where || person.role === "Team" ? facts.roleWord(person.role) : facts.proTeam(person);
    if (why_not) words = why_not;
    else if (place > -1 && where !== "own") words += ", " + facts.ordinal(place + 1) + " on your list";
    else if (place > -1 && !first) words += ", " + facts.ordinal(place + 1);
    words = esc(words);
    if (first && pick.by !== "you") words = "<em>Suggested</em>, " + words.charAt(0).toLowerCase() + words.slice(1);
    return { key: key, html: '<li class="pick' + (first ? " sel" : "") + (why_not ? " nofit" : "") + '">' +
      '<button type="button" class="body" data-do="about" data-key="' + key + '" data-k="i-' + key + '">' + mini(key, 66) +
      "<span><b>" + name(key) + "</b><small>" + words + "</small></span>" +
      '<span class="place">' + (why_not ? "" : placeInRole(key) + '<span class="sr"> in their role, </span>') + "</span>" +
      '<span class="n">' + facts.points(person.points) + '<span class="sr"> a game</span></span></button>' +
      rowButton(key, first, why_not) + "</li>" };
  }

  function rowButton(key, first, why_not) {
    if (facts.myTurn() && !why_not) {
      return '<button type="button" class="q go" data-do="select" data-key="' + key + '" data-k="s-' + key + '"' +
        ' aria-pressed="' + first + '" aria-label="Select ' + name(key) + '"' + (facts.canChoose() ? "" : " disabled") + ">" +
        (first ? icon("check", 16) + "Selected" : "Select") + "</button>";
    }
    if (facts.myTurn() || facts.me() === null) return "<span></span>";
    const listed = Draft.myList().includes(key);
    return '<button type="button" class="q" data-do="toggle" data-key="' + key + '" data-k="q-' + key + '"' +
      ' aria-pressed="' + listed + '" aria-label="' + name(key) + ' on your list">' + (listed ? "On list" : "Add") + "</button>";
  }

  // ---------- My list, my team, the board ----------
  function drawList() {
    if (Draft.isDragging()) return;
    if (facts.helping()) {
      const them = esc(facts.who(facts.up()));
      put("list", '<div class="head"><h2>' + them + "'s list</h2></div><p class=\"note\">Only " + them +
        " can see it. If you do nothing, their own suggested pick goes in at 0:00 as normal.</p>");
      return;
    }
    put("list", '<div class="head"><h2>My list</h2>' +
      '<button type="button" class="link" data-do="how-list" data-k="how-list">How it is used</button>' +
      Draft.listStatus() + "</div>" + Draft.listHtml() +
      '<div class="under-list">' +
        '<button type="button" class="btn plain" data-do="add-players" data-k="add-players">Add players</button>' +
        '<label class="inlinec"><small>Sound on my turn</small>' +
        Draft.switchHtml("sound", Draft.soundIsOn(), "Sound when it's your turn") + "</label></div>");
  }

  function drawTeam() {
    const id = facts.isOver() ? facts.me() : facts.acting();
    if (id === null) return;
    const picks = facts.picksOf(id), slots = Draft.state.slots;
    const title = id === facts.me() ? "My team" : esc(facts.who(id)) + "'s team";
    put("team", '<div class="head"><h2>' + title + "</h2><span>" + picks.length + " of " + slots.length + " picked</span></div>" +
      '<ul class="slots">' + slots.map(function (slot, number) {
        const key = Draft.keyOf(Draft.state.line_ups[id][number].item);
        return key ? filledHtml(slot, key, picks) : openHtml(slot, id);
      }).join("") + "</ul>");
  }

  function filledHtml(slot, key, picks) {
    const pick = picks.find(function (one) { return Draft.keyOf(one.item) === key; });
    const fresh = view.got && view.got.key === key;
    return "<li" + (fresh ? ' class="fresh"' : "") + '><span class="rl0">' + facts.placeWord(slot) + "</span>" + mini(key, 58) +
      "<b>" + name(key) + "</b><small>Pick " + pick.turn + "</small></li>";
  }

  function openHtml(slot, id) {
    const supply = facts.supply(slot, id);
    return '<li><span class="rl0">' + facts.placeWord(slot) + '</span><span class="hole"></span><small class="scarce">' +
      supply.left + " left. " + facts.othersNeed(supply.others, slot) + "</small></li>";
  }

  const SHORT_ROLES = { Team: "Team", Jungle: "Jng", Support: "Sup", ADC: "Bot" };

  function drawBoard() {
    const teams = Draft.state.teams, latest_first = Draft.state.feed.slice().reverse();
    const here = teams.filter(function (team) { return facts.isHere(team.team_id); }).length;
    const count = facts.isOver() ? Draft.state.picks.length + " picks" : here + " of " + teams.length + " here";
    const last = latest_first.find(function (one) { return ["pick", "bot_pick", "autopick", "assigned"].includes(one.kind); });
    let note = "";
    if (last && facts.lastPick() && facts.isOn()) {
      note = '<p class="note">' + esc(last.text) + (page.commissioner ? " Tap a pick to take the draft back to it." : "") + "</p>";
    }
    put("board-head", '<div class="head"><h2>Board</h2><span>' + count + "</span></div>" + note);
    drawGrid();
    drawRounds();
    putRows("feed", latest_first.map(function (one) {
      return { key: String(one.version), html: "<li>" + esc(one.text) + "</li>" };
    }));
  }

  // One row for each manager and one column for each round, for wide screens.
  function drawGrid() {
    const rounds = Draft.state.slots.length, rows = [{ key: "corner", html: "<span></span>" }];
    $("grid").style.setProperty("--rounds", rounds);
    $("grid").dataset.rounds = rounds;
    for (let round = 1; round <= rounds; round += 1) {
      rows.push({ key: "h" + round, html: '<span class="h">' + (round === 1 ? "Round 1" : round) + "</span>" });
    }
    Draft.state.teams.forEach(function (team) {
      const mine = team.team_id === facts.me(), away = !facts.isOver() && !facts.isHere(team.team_id);
      rows.push({ key: "t" + team.team_id, html: '<div class="tm' + (mine ? " me-t" : "") + '">' + crest(team.team_id, 24) +
        "<span>" + esc(facts.who(team.team_id)) + (away ? "<small>Away</small>" : "") + "</span></div>" });
      turnsOf(team.team_id).forEach(function (turn) {
        rows.push({ key: "c" + turn, html: cellHtml(team, turn, mine) });
      });
    });
    putRows("grid", rows);
  }

  function turnsOf(id) {
    const turns = [];
    Draft.state.order.forEach(function (team, number) { if (team === id) turns.push(number + 1); });
    return turns;
  }

  function cellHtml(team, turn, mine) {
    const pick = Draft.state.picks[turn - 1], now = facts.isOn() && turn === Draft.state.turn_no;
    const kinds = "cell kit-" + team.kit[0] + (mine ? " mine" : "") + (now ? " now" : "");
    if (!pick) return '<div class="' + kinds + ' open"><small>' + (now ? "Picking, " : "") + turn + "</small></div>";
    const key = Draft.keyOf(pick.item);
    return '<button type="button" class="' + kinds + '" data-do="cell" data-turn="' + turn + '" data-k="c-' + turn +
      '" aria-label="Pick ' + turn + ", " + name(key) + ", " + esc(facts.who(team.team_id)) + '">' +
      mini(key, 32) + "<span><b>" + shortName(key) + "</b><small>" + (SHORT_ROLES[pick.role] || pick.role) + ", " + turn +
        "</small></span></button>";
  }

  // The same for a phone: round by round, the newest on top while the draft runs.
  function drawRounds() {
    const teams = Draft.state.teams.length, over = facts.isOver();
    const last = over ? Draft.state.order.length : Draft.state.turn_no;
    const rounds = [];
    for (let first = 1; first <= last; first += teams) rounds.push(first);
    if (!over) rounds.reverse();
    let rows = [];
    rounds.forEach(function (first) {
      rows.push({ key: "r" + first, html: "<h3>Round " + ((first - 1) / teams + 1) + "</h3>" });
      for (let turn = first; turn < first + teams; turn += 1) rows.push({ key: "p" + turn, html: roundRow(turn) });
    });
    putRows("rounds", rows);
  }

  function roundRow(turn) {
    const id = Draft.state.order[turn - 1], pick = Draft.state.picks[turn - 1];
    const who = "<small>" + esc(facts.who(id)) + "</small>", mine = id === facts.me() ? " mine" : "";
    if (!pick) {
      const now = facts.isOn() && turn === Draft.state.turn_no ? '<b class="now">Picking now</b>' : "";
      return '<div class="went' + mine + '"><i>' + turn + "</i>" + crest(id, 28) + "<span>" + now + "</span>" + who + "</div>";
    }
    const key = Draft.keyOf(pick.item);
    return '<button type="button" class="went' + mine + '" data-do="cell" data-turn="' + turn + '" data-k="r-' + turn + '">' +
      "<i>" + turn + "</i>" + mini(key, 44) + "<span><b>" + name(key) + "</b> <small>" +
      facts.roleWord(pick.role) + "</small></span>" + who + "</button>";
  }

  // ---------- The tabs of a phone ----------
  function drawTabs() {
    let shown = [["players", "players", "Players"], ["list", "draft", "My list, " + facts.liveList().length],
      ["team", "team", "My team"], ["board", "board", "Board"]];
    if (facts.me() === null) shown = shown.filter(function (one) { return one[0] !== "list" && one[0] !== "team"; });
    if (facts.isOver()) shown = shown.filter(function (one) { return one[0] !== "list" && one[0] !== "players"; });
    if (!shown.some(function (one) { return one[0] === view.tab; })) view.tab = "board";
    put("tabs", "<div>" + shown.map(function (one) {
      return '<button type="button" data-do="tab" data-tab="' + one[0] + '" data-k="t-' + one[0] + '" aria-pressed="' +
        (view.tab === one[0]) + '">' + icon(one[1], 22) + one[2] + "</button>";
    }).join("") + "</div>");
    document.querySelectorAll("[data-pane]").forEach(function (pane) {
      pane.classList.toggle("shown", pane.dataset.pane === view.tab);
      pane.hidden = !shown.some(function (one) { return one[0] === pane.dataset.pane; });
    });
  }

  Draft.panes = {
    drawChips: drawChips, drawPool: drawPool, drawList: drawList, drawTeam: drawTeam,
    drawBoard: drawBoard, drawTabs: drawTabs
  };
})();
