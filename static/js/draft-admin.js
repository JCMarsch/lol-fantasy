// What the commissioner can do: start, pause, more time, pick for somebody, take picks back, the order and the clock.
// The server checks again that it is the commissioner, and writes everything down for all to see.
// Load it after draft-lobby.js.
(function () {
  "use strict";
  const Draft = window.Draft;
  const facts = Draft.facts;
  const page = Draft.page;
  const esc = Rifty.esc;

  // Sends one order. Gives back the answer, or null if it was not done, and then a window says why.
  let busy = false;

  async function command(path, body) {
    if (busy) return null;
    busy = true;
    try {
      return await Draft.ask(path, body);
    } catch (problem) {
      Draft.openSheet(function () { return problemSheet(problem); });
      return null;
    } finally {
      busy = false;
    }
  }

  // The one refusal with a way on: the pro fixtures aren't published, so the league has no weeks.
  function noWeeksSheet() {
    const practise = facts.me() === null ? "" : button("practise", "Practise instead", "plain");
    return {
      title: "No fixtures yet",
      html: "<p>The matches aren't published yet, so there are no weeks to play. Test weeks let you try the draft and what comes after it. " +
        "For your real season, make a new league.</p>" + acts(practise, button("start-test", "Add test weeks and start", "main"))
    };
  }

  function problemSheet(problem) {
    if (problem.test_weeks) return noWeeksSheet();
    let words = "No answer came, so it may or may not have been done. What the room shows is what counts.";
    if (problem.status) words = problem.message;
    const on_admin_page = page.commissioner && page.links.admin && ["setup", "rules", "no_rules"].includes(problem.code);
    return {
      title: "That didn't work",
      html: "<p>" + esc(words) + "</p>" + acts("", on_admin_page ? link(page.links.admin, "Go to Admin") : "")
    };
  }

  // The same, and the window closes when it is done.
  async function order(path, body) {
    const answer = await command(path, body);
    if (answer) Draft.closeSheet();
    return answer;
  }

  // ---------- Pieces of a window ----------
  function link(address, words) {
    return '<a class="btn main" href="' + esc(address) + '">' + words + "</a>";
  }

  function button(what, words, kind, more) {
    return '<button type="button" class="btn ' + kind + '" data-do="' + what + '" data-k="b-' + what + '"' + (more || "") +
      ">" + words + "</button>";
  }

  function acts(first, second) {
    return '<div class="acts">' + (first || '<button type="button" class="btn plain" data-close>Close</button>') +
      (second || "") + "</div>";
  }

  function row(what, sign, title, words) {
    return '<li><button type="button" class="arow" data-do="' + what + '" data-k="a-' + what + '">' + Draft.icon(sign, 22) +
      "<span><b>" + title + "</b><small>" + words + "</small></span></button></li>";
  }

  // ---------- The panel ----------
  function panel() {
    let rows = "";
    if (Draft.state.status === "lobby") rows = lobbyRows();
    else if (facts.isOn()) rows = roomRows();
    else if (page.links.correct && Draft.state.kind === "real" && !page.season_over) {
      rows = linkRow(page.links.correct, "replace", "Correct a team", "Swap one player. Everything else stays as it is");
    }
    let html = "<p>The draft is over, so there is nothing left to do here.</p>";
    if (rows) html = '<ul class="mact rows">' + rows + "</ul>";
    if (!facts.isOver()) html += "<h3>Who's here</h3>" + whoIsHere() + '<p class="note">Everyone sees what you do here.</p>';
    return { title: "Run the draft", html: html };
  }

  function linkRow(address, sign, title, words) {
    return '<li><a class="arow" href="' + esc(address) + '">' + Draft.icon(sign, 22) + "<span><b>" + title + "</b><small>" +
      words + "</small></span></a></li>";
  }

  function lobbyRows() {
    const away = Draft.awayTeams().length, real = Draft.state.kind === "real";
    let rows = row("ask-start", "play", "Start the draft", away ? facts.capital(away + " still away") : "Everyone is here") +
      row("order-random", "sort", "Draw the order", "At random. Everyone sees it at once");
    if (real) rows += row("order-last-season", "undo", "Order from last season", "Last place in the table picks first");
    rows += row("arrange", "draft", "Set the order by hand", "First pick at the top");
    if (real) rows += row("rehearse", "players", "Practice draft for everyone", "With its own lobby. Nothing in it counts");
    if (real && page.links.admin) rows += linkRow(page.links.admin, "tools", "Date and rules", "On the Admin page");
    return rows;
  }

  function roomRows() {
    const paused = Draft.state.status === "paused", up = facts.up(), last = facts.lastPick();
    const theirs = up === facts.me() ? "your own" : esc(facts.who(up)) + "'s";
    let rows = paused ? row("resume", "play", "Resume the draft", "The clock carries on from where it stopped")
      : row("pause", "pause", "Pause the draft", "The clock stops for everyone");
    if (Draft.state.pick_seconds) rows += row("more-time", "plus", "Give 60 more seconds", "To " + theirs + " clock, this pick only");
    if (up !== facts.me()) rows += row("help", "hand", "Pick for " + esc(facts.who(up)), "If they tell you who they want");
    if (last) {
      const by = last.team === facts.me() ? "picked by you" : "picked by " + facts.who(last.team);
      rows += row("ask-undo", "undo", "Undo pick " + last.turn, esc(facts.person(Draft.keyOf(last.item)).name + ", " + by));
    }
    rows += row("change-clock", "clock", "Change the clock",
      Draft.state.pick_seconds ? Draft.clockInWords(Draft.state.pick_seconds) + " a pick now" : "There is none now");
    if (paused) rows += row("arrange", "sort", "Change the coming turns", "Swap two managers' turns");
    else rows += '<li class="hint">Pause the draft to change who picks when.</li>';
    return rows;
  }

  function whoIsHere() {
    const people = Draft.state.teams.filter(function (team) { return !team.is_bot; });
    return '<ul class="mact">' + people.map(function (team) {
      const here = facts.isHere(team.team_id);
      let words = "Away. Full clock, then their list picks";
      if (facts.isEmpty(team.team_id)) words = "Nobody runs it. It picks by itself after a few seconds";
      else if (here) words = "Here, with the full clock";
      else if (team.autopick) words = "Away. Counts down from " + Draft.state.plan.away_seconds + " seconds, then their list picks";
      return "<li>" + Draft.crest(team.team_id, 28) + "<span><b>" + esc(facts.who(team.team_id)) + "</b><small>" + words +
        "</small></span>" + ((here && !team.autopick) || facts.isEmpty(team.team_id) ? "" : notComingSwitch(team)) + "</li>";
    }).join("") + "</ul>";
  }

  function notComingSwitch(team) {
    return '<label class="inlinec"><small>Not coming</small><input type="checkbox" role="switch" class="switchbox"' +
      ' data-switch="away" data-team="' + team.team_id + '" data-k="away-' + team.team_id + '"' +
      ' aria-label="' + esc(team.who) + ' is not coming"' + (team.autopick ? " checked" : "") + "></label>";
  }

  // ---------- Start ----------
  function startSheet() {
    if (Draft.state.status !== "lobby") return null;
    const away = Draft.awayTeams().map(function (team) { return team.who; });
    const empty = Draft.emptyTeamsInWords();
    let title = "Start the draft?";
    let words = (empty ? "Every manager" : "Everyone") + " is here. The clock starts for whoever picks first.";
    if (away.length === 1) {
      title = "Start without " + away[0] + "?";
      words = away[0] + " is not here yet. Their clock runs in full, then their list picks for them. They can come in at any time.";
    }
    if (away.length > 1) {
      title = "Start without " + away.length + " of you?";
      words = facts.inWords(away) + " are not here yet. Their clocks run in full, then their lists pick for them. They can come in " +
        "at any time.";
    }
    words += empty;
    const order_note = '<p class="note">The order is set at this moment, and everyone sees it.</p>';
    const wait = '<button type="button" class="btn plain" data-close>' + (away.length ? "Wait" : "Not yet") + "</button>";
    return {
      title: title,
      html: "<p>" + esc(words) + "</p>" + (Draft.orderIsKnown() ? "" : order_note) + acts(wait, button("start", "Start the draft", "main"))
    };
  }

  // ---------- Taking picks back ----------
  // What is lost is named one by one, and only counts if nobody has picked in the meantime.
  function undoSheet(turn) {
    const now = Draft.state.turn_no;
    return function () {
      const lost = Draft.state.picks.filter(function (pick) { return pick.turn >= turn; });
      if (!facts.isOn() || !lost.length || Draft.state.turn_no !== now) return null;
      const first = lost[0], name = esc(facts.person(Draft.keyOf(first.item)).name), just_one = lost.length === 1;
      const new_clock = esc(facts.who(first.team)) + (first.team === facts.me() ? " get" : " gets") +
        " a new clock, and the draft is paused until you resume it.</p>";
      return {
        title: just_one ? "Undo pick " + turn + "?" : "Go back to pick " + turn + "?",
        html: (just_one ? "<p>" + name + " can be picked again. " + new_clock : manyLost(lost) + "<p>" + new_clock + KEEP_THE_OTHERS) +
          acts("", button("undo", just_one ? "Undo " + name : "Take back " + lost.length + " picks", "main",
            ' data-turn="' + turn + '" data-now="' + now + '"'))
      };
    };
  }

  const KEEP_THE_OTHERS = '<p class="note">To change one player and keep the others, wait until the draft is over. ' +
    "Then you can correct a team on the Admin page.</p>";

  function manyLost(lost) {
    return "<p>These " + lost.length + ' picks are taken back:</p><ul class="undone">' + lost.map(function (pick) {
      return "<li>" + pick.turn + ". <b>" + esc(facts.person(Draft.keyOf(pick.item)).name) + "</b>, " + esc(facts.who(pick.team)) + "</li>";
    }).join("") + "</ul>";
  }

  // ---------- The order ----------
  // In the lobby each team stands once. In a paused draft it is one line for each turn still to come.
  let arranging = null;                                   // {teams, status, turn, version}

  function arrangeSheet() {
    if (Draft.state.status !== arranging.status || Draft.state.turn_no !== arranging.turn) return null;
    const in_lobby = arranging.status === "lobby";
    return {
      title: in_lobby ? "Set the order" : "Change the coming turns",
      html: '<p class="note">' + (in_lobby ? "First pick at the top." : "Everyone keeps the same number of turns.") + "</p>" +
        '<ol class="arrange">' + arranging.teams.map(arrangeRow).join("") + "</ol>" +
        acts("", button("save-order", "Save the order", "main"))
    };
  }

  function arrangeRow(id, place) {
    const team = esc(facts.who(id)), turn = arranging.status === "lobby" ? place + 1 : arranging.turn + place;
    const mover = function (what, sign, impossible) {
      return '<button type="button" data-do="' + what + '" data-k="' + what + "-" + place + '" data-place="' + place + '"' +
        ' aria-label="' + team + " " + what + '"' + (impossible ? " disabled" : "") + ">" + Draft.icon(sign) + "</button>";
    };
    return "<li><i>" + turn + "</i>" + Draft.crest(id, 28) + "<b>" + team + '</b><span class="ops">' +
      mover("earlier", "up", place === 0) + mover("later", "dn", place === arranging.teams.length - 1) + "</span></li>";
  }

  function swap(place, step) {
    const teams = arranging.teams, other = teams[place + step];
    teams[place + step] = teams[place];
    teams[place] = other;
    Draft.redrawSheet();
  }

  // ---------- The clock ----------
  function clockSheet() {
    if (!facts.isOn()) return null;
    const choices = [30, 45, 60, 90, 120, 180, 300, 0].map(function (seconds) {
      const now = (Draft.state.pick_seconds || 0) === seconds;
      return '<button type="button" class="btn plain" data-do="set-clock" data-seconds="' + seconds + '" aria-pressed="' + now + '">' +
        (seconds ? Draft.clockInWords(seconds) : "No clock") + "</button>";
    });
    return {
      title: "Seconds for each pick",
      html: '<p class="note">From the next pick on.</p><div class="choices">' + choices.join("") + "</div>"
    };
  }

  // ---------- Picking for somebody ----------
  async function pickForThem(key) {
    const help = facts.helping();
    if (!help) return;
    help.tokens[key] = help.tokens[key] || Draft.newToken();     // the same one if the answer got lost and they tap again
    const team = facts.up(), name = facts.person(key).name, who = facts.who(team);
    const answer = await command("/admin/assign",
      { turn: help.turn, team: team, item: Draft.itemOf(key), token: help.tokens[key], version: Draft.state.version });
    if (!answer) return;
    Draft.helping = null;
    Draft.draw();
    Draft.shout("You picked " + name + " for " + who + ".");
  }

  Object.assign(Draft.actions, {
    admin: function () { Draft.openSheet(panel); },
    "ask-start": function () { Draft.openSheet(startSheet); },
    start: function () { order("/admin/start", {}); },
    "start-test": function () { order("/admin/start", { test_weeks: true }); },
    pause: function () { order("/admin/pause", {}); },
    resume: function () { order("/admin/resume", {}); },
    "more-time": function () { order("/admin/clock", { add_seconds: 60 }); },
    "ask-undo": function () { if (facts.lastPick()) Draft.openSheet(undoSheet(facts.lastPick().turn)); },
    "undo-to": function (button) { Draft.openSheet(undoSheet(Number(button.dataset.turn))); },
    undo: function (button) {
      order("/admin/undo", { turn: Number(button.dataset.turn), current_turn: Number(button.dataset.now),
        version: Draft.state.version });
    },
    "change-clock": function () { Draft.openSheet(clockSheet); },
    "set-clock": function (button) { order("/admin/clock", { pick_seconds: Number(button.dataset.seconds) }); },
    "order-random": function () { order("/admin/order", { how: "random", version: Draft.state.version }); },
    "order-last-season": function () { order("/admin/order", { how: "reverse_last_season", version: Draft.state.version }); },
    arrange: function () {
      const teams = Draft.state.status === "lobby" ? Draft.state.teams.map(function (team) { return team.team_id; })
        : Draft.state.order.slice(Draft.state.turn_no - 1);
      arranging = { teams: teams, status: Draft.state.status, turn: Draft.state.turn_no, version: Draft.state.version };
      Draft.openSheet(arrangeSheet);
    },
    earlier: function (button) { swap(Number(button.dataset.place), -1); },
    later: function (button) { swap(Number(button.dataset.place), 1); },
    "save-order": function () { order("/admin/order", { teams: arranging.teams, version: arranging.version }); },
    rehearse: async function () {
      const answer = await command("/admin/mock", {});
      if (answer) location.href = page.address + "?draft=" + answer.draft;
    },
    help: function () {
      Draft.helping = { turn: Draft.state.turn_no, key: null, tokens: {} };
      Draft.moment.forget();                              // the room is about them now, and not about your own last pick
      Draft.closeSheet();
      Draft.showTab("players");
    },
    "stop-helping": function () {
      Draft.helping = null;
      Draft.draw();
    }
  });
  Object.assign(Draft, { command: command, pickForThem: pickForThem });
})();
