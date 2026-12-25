// Three windows of the draft room: somebody else instead, everything about one player, and leaving.
// Load it after draft-panes.js.
(function () {
  "use strict";
  const Draft = window.Draft;
  const facts = Draft.facts, page = Draft.page;
  const icon = Draft.icon, mini = Draft.mini;
  const name = Draft.name, shortName = Draft.shortName, esc = Rifty.esc;

  // Each of these gives back a function that draws the window. draft-sheets.js asks it again after every change.

  // ---------- Somebody else instead ----------
  // The rest of your list, then the best two left for each open place. On your turn this selects them. While you wait it
  // puts them on top of your list.
  function changeSheet() {
    const turn = facts.myTurn() ? Draft.state.turn_no : 0, them = facts.helping();
    return function () {
      const turn_now = facts.myTurn() ? Draft.state.turn_no : 0;
      if (!facts.isOn() || turn_now !== turn || facts.helping() !== them) return null;      // too late for this window
      const pick = turn ? facts.shownPick() : facts.serverPick(), now = pick && pick.key;
      const list = them ? [] : facts.liveList().filter(function (key) { return key !== now; });
      const rest = bestOfTheRest(list.concat(now));
      return {
        title: turn ? "Change your pick" : "Who do you want at " + facts.nextOfMine() + "?",
        html: "<p>" + (turn ? stillTime(now, them) : "Whoever you choose goes to the top of your list.") + "</p>" +
          (list.length ? "<h3>Next on your list</h3>" + list.map(candidate).join("") : "") +
          (rest.length ? "<h3>Best of the rest</h3>" + rest.map(candidate).join("") : "") +
          '<div class="acts"><button type="button" class="btn plain" data-do="browse">See everyone left</button></div>',
        after: Draft.tick
      };
    };
  }

  function stillTime(now, them) {
    const words = now ? name(now) + " is " + (them ? "suggested" : "your pick") + " at the moment." : "";
    return (Draft.timeLeft() === null ? "" : "<b data-time></b> left. ") + words;
  }

  function bestOfTheRest(without) {
    const found = [];
    facts.openSlots(facts.acting()).forEach(function (slot) {
      const good = facts.free().filter(function (key) {
        return slot.roles.includes(facts.person(key).role) && facts.fits(key) && !without.includes(key) && !found.includes(key);
      });
      found.push.apply(found, good.slice(0, 2));
    });
    return found;
  }

  function candidate(key) {
    const person = facts.person(key), turn = facts.myTurn();
    return '<button type="button" class="cand" data-do="' + (turn ? "select" : "first") + '" data-key="' + key + '" data-k="c-' + key + '"' +
      (turn && !facts.canChoose() ? " disabled" : "") + ">" + mini(key, 58) +
      "<span><b>" + name(key) + "</b><small>" + esc(Draft.roleAndTeam(person)) + "</small></span>" +
      '<span class="n">' + facts.points(person.points) + "<small>a game</small></span></button>";
  }

  // ---------- One player ----------
  function aboutSheet(key) {
    return function () {
      const person = facts.person(key), why_not = facts.whyNot(key);
      return {
        title: person.name,
        html: '<div class="about">' + mini(key, 90) + "<p>" + esc(Draft.roleAndTeam(person)) + "</p></div>" +
          '<table class="kv"><tbody>' + whatWeKnow(key).map(function (line) {
            return '<tr><th scope="row">' + line[0] + "</th><td>" + line[1] + "</td></tr>";
          }).join("") + "</tbody></table>" +
          (why_not ? '<p class="note">' + esc(why_not) + ".</p>" : "") +
          '<p class="note">The projection comes from their latest games, scored with this league\'s rules. ' +
          "It is a guide, not an order you have to follow.</p>" +
          '<div class="acts">' + listButton(key, why_not) + selectButton(key, why_not) + "</div>"
      };
    };
  }

  function whatWeKnow(key) {                              // [["Projected", "31.6 a game"], ...]
    const person = facts.person(key), id = facts.acting(), slot = id !== null && facts.isOn() && facts.slotFor(id, key);
    const same = facts.free().filter(function (one) { return facts.person(one).role === person.role; }), place = same.indexOf(key);
    const lines = [];
    let projected = "<b>" + facts.points(person.points) + "</b> a game";
    if (place > -1 && person.points !== null) projected += ", " + facts.ordinal(place + 1) + " of " + same.length + " left";
    lines.push(["Projected", projected]);
    if (person.average === null) lines.push(["So far", "No games yet"]);
    else lines.push(["So far", "<b>" + facts.points(person.average) + "</b> a game in " + person.games + (person.games === 1 ? " game" : " games")]);
    if (slot) {
      const supply = facts.supply(slot, id);
      lines.push(["Who needs one", facts.othersNeed(supply.others, slot)]);
      if (supply.cost > 0.05) lines.push(["If you wait", "Up to " + facts.points(supply.cost) + " a game less at your next pick"]);
    }
    const matches = page.first_matches[person.pro_team] || [];
    if (matches.length) lines.push(["First week", matches.map(esc).join("<br>")]);
    return lines;
  }

  function listButton(key, why_not) {
    const listed = Draft.myList().includes(key);
    if (facts.me() === null || facts.helping() || facts.isOver() || (why_not && !listed)) return "";
    return '<button type="button" class="btn plain" data-do="toggle" data-key="' + key + '" data-k="t-' + key + '">' +
      (listed ? "Remove from my list" : "Add to my list") + "</button>";
  }

  function selectButton(key, why_not) {
    if (!facts.myTurn() || why_not) return "";
    return '<button type="button" class="btn main" data-do="select" data-key="' + key + '"' + (facts.canChoose() ? "" : " disabled") + ">" +
      "Select " + shortName(key) + "</button>";
  }

  // ---------- Leaving, and how the list is used ----------
  // The short countdown can only begin once somebody has gone, so this is the place where it is offered.
  function leaveSheet() {
    if (facts.me() === null || facts.isOver() || !facts.nextOfMine()) {
      return {
        title: "Leave the draft room?",
        html: '<div class="acts"><button type="button" class="btn main" data-do="go">Leave</button></div>'
      };
    }
    let clock = "There is no clock, so everyone waits for you.";
    if (Draft.state.pick_seconds) {
      clock = "Your next turn still gets the full " + Draft.clockInWords(Draft.state.pick_seconds) + ". At 0:00 your suggested pick goes in.";
    }
    return {
      title: "Leave the draft room?",
      html: '<ul class="mact rows">' + way("go", "I'll be back", clock) +
        way("go-for-good", "I can't come back", "Your turns count down from " + Draft.state.plan.away_seconds +
          " seconds, then your list picks, so the others aren't left waiting.") +
        '</ul><p class="note">Either way, coming back gives you the full clock again.</p>'
    };
  }

  function way(what, title, words) {
    return '<li><button type="button" class="arow" data-do="' + what + '"><span><b>' + title + "</b><small>" + words + "</small></span>" +
      icon("right", 20) + "</button></li>";
  }

  function howListSheet() {
    return {
      title: "How your list is used",
      html: "<p>Your suggested pick is the first on your list who is free and fits your team. If nobody on it does, it is the " +
        "best projected player who fits.</p><p>It goes in at 0:00 on your turn, unless you select somebody else or lock in " +
        "before that. Only you can see your list.</p>"
    };
  }

  Draft.windows = { change: changeSheet, about: aboutSheet, leave: leaveSheet, howList: howListSheet };
})();
