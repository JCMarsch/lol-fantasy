// Answers from the state of the draft, for whoever draws something: who is up, who fits, how many are left.
// Nothing here changes anything or touches the page. Load it after draft-talk.js.
(function () {
  "use strict";
  const Draft = window.Draft;
  const page = Draft.page;

  const LOW = 15000;                                      // ms: from here on the clock is lit up

  // ---------- Words ----------
  const ROLE_WORDS = { ADC: "Bot", Team: "Pro team" };

  function roleWord(role) {
    return ROLE_WORDS[role] || role;
  }

  function low(role) {
    return roleWord(role).toLowerCase();
  }

  function ordinal(number) {                              // 1st, 2nd, 3rd, 4th, 11th, 21st
    const teen = number % 100 > 10 && number % 100 < 14;
    return number + (teen ? "th" : { 1: "st", 2: "nd", 3: "rd" }[number % 10] || "th");
  }

  function inWords(things) {                              // "a, b and c"
    return things.length > 1 ? things.slice(0, -1).join(", ") + " and " + things[things.length - 1] : things[0] || "";
  }

  function capital(text) {
    return text.charAt(0).toUpperCase() + text.slice(1);
  }

  function isAre(key) {                                    // "Calix is", "T1 are"
    return person(key).role === "Team" ? "are" : "is";
  }

  function points(number) {
    return number === null || number === undefined ? "–" : number.toFixed(1);
  }

  // 83400 ms -> "1:24". A second counts until it is quite over, so 0:00 really means that the time is up.
  function minutes(ms) {
    const seconds = Math.max(0, Math.ceil(ms / 1000)), two = function (number) { return String(number).padStart(2, "0"); };
    if (seconds < 3600) return Math.floor(seconds / 60) + ":" + two(seconds % 60);
    return Math.floor(seconds / 3600) + ":" + two(Math.floor(seconds / 60) % 60) + ":" + two(seconds % 60);
  }

  // ---------- Teams and turns ----------
  // My own team, or null for a commissioner who doesn't play and for a team that came after the draft had begun.
  function me() {
    return Draft.state.teams.some(function (team) { return team.team_id === page.me; }) ? page.me : null;
  }

  function team(id) {
    return Draft.state.teams.find(function (one) { return one.team_id === id; });
  }

  function who(id) {
    return id === me() ? "You" : team(id).who;
  }

  function isOn() {
    return Draft.state.status === "running" || Draft.state.status === "paused";
  }

  function isOver() {
    return Draft.state.status === "complete" || Draft.state.status === "cancelled";
  }

  function up() {                                         // the team whose turn it is
    return isOn() ? Draft.state.order[Draft.state.turn_no - 1] : null;
  }

  // The commissioner can pick for whoever is up. Then Draft.helping is {turn, key}, only on this device.
  function helping() {
    return Draft.helping && Draft.helping.turn === Draft.state.turn_no && up() !== null ? Draft.helping : null;
  }

  function acting() {                                     // the team the room is about: mine, or the one being helped
    return helping() ? up() : me();
  }

  function myTurn() {                                     // is it up to the person in front of this screen?
    return up() !== null && acting() === up();
  }

  function nextTurn(id, from) {
    const order = Draft.state.order;
    for (let turn = from; turn <= order.length; turn += 1) if (order[turn - 1] === id) return turn;
    return null;
  }

  function lastPick() {
    return Draft.state.picks[Draft.state.picks.length - 1] || null;
  }

  function picksOf(id) {
    return Draft.state.picks.filter(function (pick) { return pick.team === id; });
  }

  // ---------- Players ----------
  // Worked out once for each new state, because every row of the list asks for it.
  let owner = {}, seen_picks = null;

  function ownerOf(key) {
    if (seen_picks !== Draft.state.picks) {
      seen_picks = Draft.state.picks;
      owner = {};
      seen_picks.forEach(function (pick) { owner[Draft.keyOf(pick.item)] = pick.team; });
    }
    return owner[key] || null;
  }

  function person(key) {
    return Draft.people[key] ||
      { key: key, name: "Unknown", role: "", pro_team: "", points: null, look: Draft.people[Draft.best_first[0]].look };
  }

  function free() {                                       // everybody who is left, best projected first
    return Draft.best_first.filter(function (key) { return !ownerOf(key); });
  }

  // The entry of a player's pro team, with its badge and full name. Not every league has pro teams to draft.
  function clubOf(player) {
    const found = Draft.best_first.find(function (key) {
      return key.startsWith("team:") && person(key).pro_team === player.pro_team;
    });
    return found ? person(found) : null;
  }

  function proTeam(player) {
    const club = clubOf(player);
    return club ? club.name : player.pro_team;
  }

  // Why the acting team can't take somebody, or null if it can. The server has worked it out for every role.
  function whyNot(key) {
    const id = acting(), blocked = (helping() ? Draft.state.blocked_for_them : Draft.state.blocked) || {};
    if (id === null) return null;
    if (ownerOf(key)) return "Picked by " + who(ownerOf(key));
    const reason = blocked[person(key).role];
    if (reason === "no_slot") return "No place left for " + aRole(person(key).role);
    if (reason) return "Another team still needs " + aRole(person(key).role);
    return null;
  }

  function fits(key) {
    return whyNot(key) === null;
  }

  function aRole(role) {                                  // "a mid", "a pro team"
    return "a " + low(role);
  }

  // ---------- Line-ups ----------
  function openSlots(id) {
    const line_up = Draft.state.line_ups[id];
    return Draft.state.slots.filter(function (slot, number) { return !line_up[number].item; });
  }

  // Where somebody would go. A place for one role is filled before one that takes any role, as on the server.
  function slotFor(id, key) {
    const role = person(key).role;
    const open = openSlots(id).filter(function (slot) { return slot.roles.includes(role); });
    return open.find(function (slot) { return slot.roles.length === 1; }) || open[0] || null;
  }

  // "support, flex and pro team", or "2 players" where a place has no name of its own
  function placesInWords(slots) {
    const named = slots.filter(function (slot) { return !slot.slot.startsWith("Player "); });
    const other = slots.length - named.length;
    const words = named.map(function (slot) { return slot.slot === "Flex" ? "flex" : low(slot.slot); });
    if (other) words.push(other + (other === 1 ? " player" : " players"));
    return inWords(words);
  }

  // How many are left for a place, how many other teams still have it open, and what waiting would cost: the best one
  // left now, minus the best one left at your next pick if every team before you that needs one takes one.
  function supply(slot, id) {
    const left = free().filter(function (key) { return slot.roles.includes(person(key).role); });
    const has_it_open = function (other) {
      return openSlots(other).some(function (open) { return open.slot === slot.slot; });
    };
    const others = Draft.state.teams.map(function (one) { return one.team_id; })
      .filter(function (other) { return other !== id && has_it_open(other); });
    const now = nextTurn(id, Draft.state.turn_no), next = now && nextTurn(id, now + 1);
    let cost = null;
    if (next && left.length) {
      const between = Draft.state.order.slice(now, next - 1);
      const rivals = others.filter(function (other) { return between.includes(other); }).length;
      const later = person(left[Math.min(rivals, left.length - 1)]).points;
      if (person(left[0]).points !== null && later !== null) cost = person(left[0]).points - later;
    }
    return { left: left.length, others: others.length, cost: cost };
  }

  function othersNeed(number, slot) {
    const name = slot.slot.startsWith("Player ") ? "a player" : slot.slot === "Flex" ? "a flex player" : aRole(slot.slot);
    if (!number) return "Nobody else needs " + name;
    return number + (number === 1 ? " other needs " : " others need ") + name;
  }

  // ---------- My list and the suggested pick ----------
  function liveList() {                                   // those on my list who are free and fit. Only they count
    return Draft.myList().filter(function (key) { return !ownerOf(key) && (!isOn() || !blockedForMe(key)); });
  }

  function skipped() {                                    // the rest of it, without those I have drafted myself
    return Draft.myList().filter(function (key) { return !liveList().includes(key) && ownerOf(key) !== me(); });
  }

  function blockedForMe(key) {
    return Boolean((Draft.state.blocked || {})[person(key).role]);
  }

  // Who goes in if the time runs out now, as the server has it: {key, by}. by: "you", "list" or "best"
  function serverPick() {
    if (helping()) return bestForThem();
    const suggested = Draft.state.suggested;
    if (!suggested) return null;
    return { key: Draft.keyOf(suggested.item), by: { chosen: "you", queue: "list", auto: "best" }[suggested.source] };
  }

  function bestForThem() {
    const best = free().find(fits);
    return best ? { key: best, by: "best" } : null;
  }

  // Who stands in the panel, and who Lock in takes. While your tap is on its way that is already the new one.
  function shownPick() {
    if (helping() && helping().key) return { key: helping().key, by: "you" };
    if (!helping() && Draft.lock) return { key: Draft.lock.key, by: "you" };
    if (!helping() && Draft.tap) return { key: Draft.tap.key, by: "you" };
    return serverPick();
  }

  // The suggestion as it would be without your own tap. It heads the list of players, so that a tap never moves a row.
  function usualPick() {
    const first = helping() ? null : liveList()[0];
    return first || free().find(fits) || null;
  }

  // Is the short countdown running, because whoever is up is away and lets their list pick?
  function isShort() {
    return Boolean(Draft.state.is_countdown);
  }

  function isHere(id) {
    return Draft.here.includes(id) || Boolean(team(id).is_bot);
  }

  // A team that nobody runs yet. It never keeps the others waiting: its pick goes in after a few seconds.
  function isEmpty(id) {
    return !team(id).is_bot && !team(id).manager;
  }

  // ---------- This moment ----------
  // "held" while paused, "closing" when the time is up but the answer is not there yet, "low" near the end, or "open"
  function phase() {
    const left = Draft.timeLeft();
    if (Draft.state.status === "paused") return "held";
    if (left !== null && left <= 0) return "closing";
    return left !== null && left < LOW ? "low" : "open";
  }

  // Until when a tap still counts: a moment longer than 0:00, so a change made at the last second gets through.
  function canStillAct() {
    const left = Draft.timeLeft();
    return Draft.state.status === "running" && !Draft.stopped && (left === null || left > -Draft.state.grace_ms);
  }

  function canChoose() {                                  // in a paused draft only the commissioner's own help goes on
    return helping() ? true : canStillAct() && !(Draft.lock && Draft.lock.status === "sending");
  }

  function nextOfMine() {
    return me() === null || !isOn() ? null : nextTurn(me(), Draft.state.turn_no);
  }

  // "Support and pro team left to fill. Your next pick is 36."
  function whatIsLeft() {
    const open = openSlots(me());
    if (!open.length) return "Your team is full.";
    return capital(placesInWords(open)) + " left to fill." + (nextOfMine() ? " Your next pick is " + nextOfMine() +
      "." : "");
  }

  // For a moment after your turn has begun Lock in does not listen. It comes up where Change was a second ago, or, with
  // two picks in a row, where Lock in was. A finger that was already on its way must not draft anybody.
  function tooSoon() {
    return !helping() && Draft.since(Draft.view.turn_began) < 700;
  }

  // Did the clock pick, and not a person?
  function isAutomatic(source) {
    return ["chosen", "queue", "auto"].includes(source);
  }

  // "Tom took DuDu", for one line
  function shortLast(pick) {
    const team = who(pick.team), player = person(Draft.keyOf(pick.item)).name;
    if (isAutomatic(pick.source) && !isEmpty(pick.team)) return team + " ran out of time: " + player;
    return team + (pick.source === "commissioner" ? " got " : " took ") + player;
  }

  function placeWord(slot) {
    return slot.slot === "Team" ? "Pro team" : roleWord(slot.slot);
  }

  Draft.facts = {
    roleWord: roleWord, low: low, aRole: aRole, ordinal: ordinal, inWords: inWords, capital: capital, points: points,
    minutes: minutes,
    me: me, team: team, who: who, isOn: isOn, isOver: isOver, up: up, helping: helping, acting: acting, myTurn: myTurn,
    nextTurn: nextTurn, lastPick: lastPick, picksOf: picksOf, ownerOf: ownerOf, person: person, free: free, proTeam: proTeam,
    clubOf: clubOf,
    whyNot: whyNot, fits: fits, openSlots: openSlots, slotFor: slotFor, placesInWords: placesInWords, supply: supply,
    othersNeed: othersNeed, liveList: liveList, skipped: skipped, serverPick: serverPick, shownPick: shownPick,
    usualPick: usualPick, isShort: isShort, isHere: isHere, isEmpty: isEmpty, phase: phase, canStillAct: canStillAct, canChoose: canChoose,
    nextOfMine: nextOfMine, whatIsLeft: whatIsLeft, isAutomatic: isAutomatic, tooSoon: tooSoon, shortLast: shortLast,
    placeWord: placeWord, isAre: isAre
  };
})();
