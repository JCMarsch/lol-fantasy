// The moment your pick is in, and the page at the end of the draft. Load it after draft-windows.js.
(function () {
  "use strict";
  const Draft = window.Draft;
  const facts = Draft.facts, view = Draft.view, page = Draft.page;
  const $ = Draft.$, icon = Draft.icon;
  const name = Draft.name, esc = Rifty.esc;

  // ---------- Your pick has landed ----------
  const still = window.matchMedia("(prefers-reduced-motion: reduce)");
  let got_timer;

  // pick: from the state. lost: what I was still saving when it went in, or null.
  function celebrate(pick, lost) {
    const key = Draft.keyOf(pick.item);
    const place = Draft.state.line_ups[facts.me()].find(function (one) { return Draft.keyOf(one.item) === key; });
    view.got = {
      key: key, turn: pick.turn, source: pick.source, slot: place ? place.slot : pick.role,
      lost: lost && lost.key !== key ? lost.key : null
    };
    const by_me = !facts.isAutomatic(pick.source) && pick.source !== "commissioner";
    const big = by_me && facts.isOn() && !facts.myTurn();     // no large moment while the next pick is waiting for you
    document.body.classList.toggle("taken", big);
    if (big) {
      view.filter = "fit";
      land(view.got);
    }
    const words = Draft.stage.gotInWords();
    Draft.shout((words[0] + ". " + words[1] + " " + facts.whatIsLeft()).trim());
    clearTimeout(got_timer);
    got_timer = setTimeout(endCelebration, big ? 9000 : 30000);
  }

  function endCelebration() {
    forget();
    Draft.draw();
  }

  function forget() {                                     // a pick was taken back, or the draft is over
    clearTimeout(got_timer);
    view.got = view.took = null;
    document.body.classList.remove("taken");
  }

  // The flakes fall, and then the card drops from the painting into its place. Nothing waits for it, and every button
  // works meanwhile. Somebody who asked for less movement sees the card in its place at once.
  function land(pick) {
    if (still.matches || document.hidden) return;
    if (Draft.narrow.matches && window.scrollY > 40) window.scrollTo(0, 0);
    const soft = "cubic-bezier(.23, 1, .32, 1)";
    view.flying = pick.slot;
    setTimeout(function () {                              // the room is drawn by now
      document.querySelectorAll(".flakes i").forEach(function (flake, number) {
        const at_rest = getComputedStyle(flake).transform;
        const above = "translateY(-" + (90 + number % 4 * 40) + "px) rotate(" + number * 50 + "deg)";
        flake.animate([{ transform: above, opacity: 0 }, { opacity: 1, offset: 0.3 }, { transform: at_rest, opacity: 1 }],
          { duration: 760 + number % 5 * 90, easing: soft, fill: "backwards" });
      });
    }, 0);
    setTimeout(function () { drop(pick, soft); }, 900);
  }

  function drop(pick, soft) {
    const card = $("lineup-cards").querySelector('[data-row="' + pick.slot + '"] .card'), painting = $("paint").lastElementChild;
    if (view.got !== pick || !card || !card.offsetHeight || !painting) return landed();
    const place = card.getBoundingClientRect(), from = painting.getBoundingClientRect(), copy = card.cloneNode(true);
    copy.classList.add("fly");
    copy.setAttribute("aria-hidden", "true");
    ["left", "top", "width", "height"].forEach(function (side) { copy.style[side] = place[side] + "px"; });
    document.body.append(copy);
    const size = Math.min(3, from.height * 0.7 / place.height), wide = window.innerWidth > 1099;
    const across = from.left + from.width * (wide ? 0.42 : 0.55) - place.left - place.width / 2;
    const down = from.top + from.height * 0.56 - place.top - place.height / 2;
    const start = "translate(" + across + "px, " + down + "px) scale(";
    const flight = copy.animate([
      { transform: start + size * 0.94 + ")", opacity: 0, easing: soft },
      { transform: start + size + ")", opacity: 1, offset: 0.3, easing: "cubic-bezier(.77, 0, .175, 1)" },
      { transform: "none", opacity: 1 }
    ], { duration: 760, fill: "forwards" });
    flight.onfinish = function () {
      copy.remove();
      landed();
    };
  }

  function landed() {
    view.flying = "";
    Draft.stage.drawLineup();
  }

  // ---------- The end ----------
  function endHtml() {
    const me = facts.me(), real = Draft.state.kind === "real";
    const correct = real && page.commissioner && !page.season_over ? link(page.links.correct, "Correct a pick", "plain") : "";
    const back = '<a class="btn main" href="' + esc(page.address) + '">Back to the draft</a>';
    if (me === null) {
      return '<div class="done-lead"><h2>All teams are drafted</h2><div class="acts">' + correct +
        (real ? link(page.links.home, "Go to this week", "main") : back) + "</div></div>";
    }
    const picks = facts.picksOf(me), cards = Draft.state.line_ups[me].filter(function (one) { return one.item; });
    const first = picks.find(function (pick) { return pick.item[0] === "player"; }) || picks[0];
    const next = real ? Draft.state.first_up || "Your team is ready" : "Ready for the real one?";
    return '<div class="fin-t"><p class="lockline">' + icon("check", 18) + (real ? "Your team" : "Your practice team") + "</p>" +
      "<h2>" + esc(facts.team(me).name) + "</h2>" + (first ? "<p>First pick: " + name(Draft.keyOf(first.item)) + "</p>" : "") + "</div>" +
      '<ul class="hand' + (cards.length === 7 ? " seven" : "") + '">' + cards.map(endCard).join("") + "</ul>" +
      '<div class="done-lead"><h2>' + esc(next) + '</h2><div class="acts">' + correct +
      '<button type="button" class="btn plain" data-do="share" data-k="share">Share the team</button>' +
      (real ? link(page.links.team, "Go to my team", "main") : back) + "</div></div>";
  }

  function link(address, words, kind) {
    return address ? '<a class="btn ' + kind + '" href="' + esc(address) + '">' + words + "</a>" : "";
  }

  function endCard(place) {
    const key = Draft.keyOf(place.item);
    const pick = facts.picksOf(facts.me()).find(function (one) { return Draft.keyOf(one.item) === key; });
    // "Player 1" says nothing about them, so such a place shows the role they play.
    const role = place.slot.startsWith("Player ") ? facts.person(key).role : place.slot;
    return '<li class="card-slot">' + Rifty.cardHtml(facts.person(key).look,
      { role: role === "Team" ? "Team" : facts.roleWord(role), note: "Pick " + pick.turn }) + "</li>";
  }

  // Plain words only: photos may not leave the login.
  async function share() {
    const me = facts.me();
    const lines = Draft.state.line_ups[me].filter(function (one) { return one.item; }).map(function (one) {
      const person = facts.person(Draft.keyOf(one.item));
      return facts.roleWord(person.role) + ": " + person.name;
    });
    const text = facts.team(me).name + "\n" + lines.join("\n");
    try {
      if (navigator.share) await navigator.share({ text: text });
      else {
        await navigator.clipboard.writeText(text);
        Rifty.toast("Your team is copied. Paste it where you like.");
      }
    } catch (problem) {
      if (problem.name === "AbortError") return;          // they closed the phone's own window
      Draft.openSheet(function () { return { title: "Your team", html: '<p class="plain-text">' + esc(text) + "</p>" }; });
    }
  }

  Draft.moment = { celebrate: celebrate, forget: forget, endHtml: endHtml, share: share };
})();
