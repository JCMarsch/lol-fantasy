// The room before the draft: when it starts, who is here, my list, and "I can't make it". Load it after draft-list.js.
(function () {
  "use strict";
  const Draft = window.Draft;
  const facts = Draft.facts;
  const page = Draft.page;
  const esc = Rifty.esc;
  const DAY = 24 * 60 * 60 * 1000;

  // ---------- When ----------
  function start() {
    return Draft.state.scheduled_at ? Date.parse(Draft.state.scheduled_at) : null;
  }

  // In the time zone of the person's account, like every other time on the site.
  function momentInWords(moment) {
    const write = function (at, how) {
      return new Intl.DateTimeFormat("en-GB", Object.assign({ timeZone: page.time_zone }, how)).format(at);
    };
    const day = { weekday: "short", day: "numeric", month: "short" };
    const time = write(moment, { hour: "2-digit", minute: "2-digit" });
    if (write(moment, day) === write(Draft.serverTime(), day)) return "at " + time;
    return "on " + write(moment, day).replace(",", "") + ", " + time;
  }

  // The large figure in the bar. draft.js asks for it four times a second.
  function countdown() {
    const left = start() === null ? null : start() - Draft.serverTime();
    if (left === null || left <= 0) return "";
    return left < DAY ? facts.minutes(left) : Math.floor(left / DAY) + (left < 2 * DAY ? " day" : " days");
  }

  function heading() {
    if (Draft.state.kind === "mock") return "Practice draft for everyone";
    if (start() === null) return "The draft has no date yet";
    if (start() > Draft.serverTime()) return "The draft starts " + momentInWords(start());
    // Nothing starts by itself at that time, so say who has to do it.
    return page.commissioner ? "It's time to start" : "Waiting for the commissioner to start";
  }

  function planInWords() {
    const plan = Draft.state.plan, teams = Draft.state.teams.length;
    const clock = plan.pick_seconds ? clockInWords(plan.pick_seconds) + " a pick" : "no clock";
    return page.league + ", " + teams + (teams === 1 ? " team, " : " teams, ") + plan.rounds + " rounds, " + clock;
  }

  function clockInWords(seconds) {
    if (seconds % 3600 === 0) return seconds / 3600 + (seconds === 3600 ? " hour" : " hours");
    if (seconds % 60 === 0 && seconds > 60) return seconds / 60 + " minutes";
    return seconds + " seconds";
  }

  function barHtml() {
    const boss = page.commissioner;
    const admin = '<button type="button" class="tool admin" data-do="admin" data-k="admin">' + Draft.icon("tools", 22) + "Admin</button>";
    const start_now = '<button type="button" class="btn white" data-do="ask-start" data-k="ask-start">Start now</button>';
    return '<div class="bar-in"><div class="bar-1"><a class="tool leave" href="' + esc(page.links.home) + '">' + Draft.icon("left") +
      'Leave</a><span class="where"></span>' + (boss ? admin : "") + "</div>" +
      '<div class="clock"><div class="time"><span data-time></span></div>' +
      "<div><h1>" + esc(heading()) + "</h1><p>" + esc(planInWords()) + "</p></div></div>" + (boss ? start_now : "") + "</div>";
  }

  // ---------- Who's here ----------
  function orderIsKnown() {
    return Draft.state.order_is_set || Draft.state.plan.first_pick === "manual";
  }

  function awayTeams() {
    return Draft.state.teams.filter(function (team) { return !facts.isHere(team.team_id) && !team.autopick && !facts.isEmpty(team.team_id); });
  }

  // "Second and Third have no manager, so they pick by themselves after a few seconds."
  function emptyTeamsInWords() {
    const names = Draft.state.teams.filter(function (team) { return facts.isEmpty(team.team_id); }).map(function (team) { return team.name; });
    if (!names.length) return "";
    if (names.length === 1) return " " + names[0] + " has no manager, so it picks by itself after a few seconds.";
    return " " + (names.length < 4 ? facts.inWords(names) : names.length + " teams") + " have no manager, so they pick by themselves after a few seconds.";
  }

  function seatsHtml() {
    return "<h2>Who's here</h2><p class=\"note\">" + esc(whoIsHereInWords()) + '</p><ol class="seats">' +
      Draft.state.teams.map(seatHtml).join("") + "</ol>";
  }

  function whoIsHereInWords() {
    const teams = Draft.state.teams, away = awayTeams();
    const here = teams.filter(function (team) { return facts.isHere(team.team_id); }).length;
    let words = here + " of " + teams.length + (teams.length === 1 ? " is here." : " are here.");
    if (away.length === 1) words += " If " + away[0].who + " is still away on their turn, their list picks when the clock reaches 0:00.";
    if (away.length > 1) words += " For whoever is still away on their turn, their list picks when the clock reaches 0:00.";
    words += emptyTeamsInWords();
    if (orderIsKnown()) return words;
    if (Draft.state.plan.first_pick !== "reverse_last_season") return words + " The order is drawn when the draft starts.";
    return words + " The order comes from last season's table, last place first, when the draft starts.";
  }

  function seatHtml(team, number) {
    const mine = team.team_id === facts.me(), here = facts.isHere(team.team_id);
    const where = facts.isEmpty(team.team_id) ? "Picks itself" : team.autopick ? "List picks" : here ? "Here" : "Away";
    return '<li class="kit-' + team.kit[0] + (mine ? " mine" : "") + '">' + (orderIsKnown() ? "<i>" + (number + 1) + "</i>" : "") + Draft.crest(team.team_id, 36) +
      "<span><b>" + esc(team.name) + "</b><small>" + esc(mine ? "You" : team.manager || "Nobody runs it") + "</small></span>" +
      '<em class="' + (where === "Here" ? "on" : "") + '">' + where + "</em></li>";
  }

  // ---------- My list ----------
  function myTurns() {                                    // snake: the order turns round after each round
    const teams = Draft.state.teams.length, plan = Draft.state.plan, turns = [];
    const seat = Draft.state.teams.findIndex(function (team) { return team.team_id === facts.me(); });
    for (let round = 0; round < plan.rounds; round += 1) {
      turns.push(round * teams + (plan.order === "snake" && round % 2 ? teams - seat : seat + 1));
    }
    return turns.map(facts.ordinal);
  }

  function lobbyListHtml() {
    if (facts.me() === null) {
      return "<h2>You're watching</h2>" +
        '<p class="note">You have no team in this draft. You can see everything that happens in it.</p>';
    }
    let note = "Who you want, best first. The first one left who fits is your suggested pick.";
    if (orderIsKnown()) {
      const turns = myTurns(), then = turns.length > 1 ? ", then " + facts.inWords(turns.slice(1)) : "";
      note = "You pick " + turns[0] + then + ". The first one left who fits is your suggested pick.";
    }
    return '<div class="list-h"><h2>Your list</h2>' + Draft.listStatus() + '</div><p class="note">' + note + "</p>" + Draft.listHtml() +
      '<button type="button" class="btn" data-do="add-players" data-k="add-players">Add players</button>';
  }

  // ---------- Before you start ----------
  function check(sign, title, words, button) {
    return "<li>" + Draft.icon(sign, 22) + "<span><b>" + title + "</b><small>" + words + "</small></span>" + button +
      "</li>";
  }

  function switchHtml(what, on, label) {
    return '<input type="checkbox" role="switch" class="switchbox" data-switch="' + what + '" data-k="switch-' + what +
      '" aria-label="' + esc(label) + '"' + (on ? " checked" : "") + ">";
  }

  function beforeHtml() {
    return '<h2>Before you start</h2><ul class="checks">' + checksHtml() + "</ul>" + howItWorksHtml();
  }

  function checksHtml() {
    const me = facts.me(), real = Draft.state.kind === "real", practice = real && Draft.state.practice;
    let rows = "";
    if (me !== null && real) {
      rows += check("draft", "I can't make it, use my list", "Your turns count down from " + Draft.state.plan.away_seconds +
        " seconds, then the first on your list who fits goes in. If you come into the room after all, that stops.",
      switchHtml("autopick", facts.team(me).autopick, "I can't make it, use my list"));
    }
    rows += check("bell", "Sound when it's your turn", "A browser only allows it after you tap.",
      switchHtml("sound", Draft.soundIsOn(), "Sound when it's your turn"));
    if (practice) {
      rows += check("players", "A practice draft is open", "Nothing in it counts.",
        '<a class="btn" href="' + esc(page.address) + "?draft=" + practice + '">Go there</a>');
    } else if (real && me !== null && Draft.state.teams.length < 2) {
      rows += page.commissioner && page.links.teams
        ? check("players", "Try a practice draft", "It needs a second team. An empty one will do.",
          '<a class="btn" href="' + esc(page.links.teams) + '">Add a team</a>')
        : check("players", "Try a practice draft", "It needs a second team, so wait until somebody else is in.", "");
    } else if (real && me !== null) {
      rows += check("players", "Try a practice draft", "The same room against bots. Nothing in it counts.",
        '<button type="button" class="btn" data-do="practise" data-k="practise">Practise</button>');
    }
    if (page.may_end) {
      rows += check("x", "End this practice draft", "It goes away for everyone.",
        '<button type="button" class="btn" data-do="end-practice" data-k="end-practice">End it</button>');
    }
    return rows;
  }

  function howItWorksHtml() {
    let clock = "There is no clock, so nothing goes in until you do.";
    if (Draft.state.plan.pick_seconds) clock = "If you don't, your suggested pick goes in at 0:00, and never before.";
    return '<h2>How a pick works</h2><ol class="steps">' +
      "<li><b>You see your suggested pick</b>" +
      "<span>The first on your list who fits, or the best projected if nobody on it does.</span></li>" +
      "<li><b>Change it if you like</b>" +
      "<span>Select somebody else, as often as you want. The last one saved counts.</span></li>" +
      "<li><b>Lock in</b><span>They are yours straight away. " + clock + "</span></li></ol>";
  }

  function drawLobby() {
    Draft.put("bar", barHtml());
    Draft.put("seats", seatsHtml());
    if (!Draft.isDragging()) Draft.put("lobby-list", lobbyListHtml());
    Draft.put("before", beforeHtml());
    document.title = heading() + " | " + page.league;
  }

  // ---------- The window with everybody, to add them to the list ----------
  // The search box stays as it is while the names under it change.
  const looking = { role: "", text: "" };

  function addSheet() {
    const all = Draft.best_first.map(function (key) { return facts.person(key).role; });
    const roles = ["Top", "Jungle", "Mid", "ADC", "Support", "Team"].filter(function (role) { return all.includes(role); });
    const chips = [""].concat(roles).map(function (role) {
      return '<button type="button" data-do="add-role" data-role="' + role + '">' + (role ? facts.roleWord(role) : "All roles") + "</button>";
    });
    return {
      title: "Add to your list",
      html: '<div class="adding"><label class="find">' + Draft.icon("search") + '<span class="sr">Search players</span>' +
        '<input type="search" id="add-find" placeholder="Search name or pro team" autocomplete="off"></label>' +
        '<div class="chips" role="group" aria-label="Role">' + chips.join("") + '</div><ul class="pool" id="add-rows"></ul></div>',
      after: drawAddRows
    };
  }

  function drawAddRows() {
    document.querySelectorAll('[data-do="add-role"]').forEach(function (chip) {
      chip.setAttribute("aria-pressed", chip.dataset.role === looking.role);
    });
    const rows = Draft.best_first.filter(function (key) {
      const person = facts.person(key);
      return (!looking.role || person.role === looking.role) && matches(person, looking.text);
    }).map(addRow);
    if (!rows.length) {
      const words = "<b>Nobody matches that</b><p>Check the spelling, or choose another role.</p>";
      rows.push({ key: "none", html: '<li class="empty">' + words + "</li>" });
    }
    Draft.putRows("add-rows", rows);
  }

  function addRow(key) {
    const person = facts.person(key), place = Draft.myList().indexOf(key);
    return { key: key, html: '<li class="pick"><div class="body">' + Draft.mini(key, 58) + "<span><b>" + Draft.name(key) + "</b><small>" +
      esc(roleAndTeam(person)) + '</small></span><span class="n">' + facts.points(person.points) + "</span></div>" +
      '<button type="button" class="q" data-do="toggle" data-key="' + key + '" data-k="add-' + key + '"' +
      ' aria-pressed="' + (place > -1) + '" aria-label="' + Draft.name(key) + ' on your list">' +
      (place > -1 ? facts.ordinal(place + 1) : "Add") + "</button></li>" };
  }

  function matches(person, text) {
    const words = (person.name + " " + person.pro_team + " " + facts.proTeam(person)).toLowerCase();
    return words.includes(text.trim().toLowerCase());
  }

  function roleAndTeam(person) {
    return person.role === "Team" ? "Pro team" : facts.roleWord(person.role) + ", " + facts.proTeam(person);
  }

  document.addEventListener("input", function (event) {
    if (event.target.id !== "add-find") return;
    looking.text = event.target.value;
    drawAddRows();
  });

  Object.assign(Draft.actions, {
    "add-players": function () {
      looking.role = looking.text = "";
      Draft.openSheet(addSheet);
    },
    "add-role": function (chip) {
      looking.role = chip.dataset.role;
      drawAddRows();
    },
    practise: async function () {
      const answer = await Draft.command("/mock", {});
      if (answer) location.href = page.address + "?draft=" + answer.draft;
    },
    "end-practice": async function () {
      if (await Draft.command(page.commissioner ? "/admin/mock/end" : "/mock/end", {})) location.href = page.address;
    }
  });

  Object.assign(Draft, {
    drawLobby: drawLobby, countdown: countdown, awayTeams: awayTeams, emptyTeamsInWords: emptyTeamsInWords, orderIsKnown: orderIsKnown, switchHtml: switchHtml,
    clockInWords: clockInWords, matches: matches, roleAndTeam: roleAndTeam
  });
})();
