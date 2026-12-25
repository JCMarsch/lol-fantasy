// The forms for making and changing a league. Everything can be sent without it: then all questions are on
// the page at once, and the server checks the answers. This hides what doesn't matter and counts the players.
(function () {
  "use strict";
  document.documentElement.classList.add("js");

  // ---------- Copying a link ----------
  document.querySelectorAll("[data-copy]").forEach(function (button) {
    button.addEventListener("click", async function () {
      const link = document.getElementById(button.dataset.copy).textContent.trim();
      try {
        await navigator.clipboard.writeText(link);
        Rifty.toast("The link is copied.");
      } catch (problem) {                                // an old phone, or no permission
        getSelection().selectAllChildren(document.getElementById(button.dataset.copy));
        Rifty.toast("Hold the link to copy it.");
      }
    });
  });

  const form = document.querySelector(".rulesform");
  if (!form) return;
  const competitions = JSON.parse(document.getElementById(form.dataset.competitions).textContent);

  // What is chosen or typed now. A question that is fixed is not on the form, and then it is undefined.
  function answer(name) {
    const chosen = form.querySelector('[name="' + name + '"]:checked');
    const field = form.querySelector('[name="' + name + '"]');
    if (field && field.type === "radio") return chosen ? chosen.value : undefined;
    return field ? field.value : undefined;
  }

  function competition() {
    const chosen = answer("competition_id");
    return competitions.find(function (one) { return String(one.id) === chosen; }) || competitions[0];
  }

  // ---------- Questions that do nothing at the moment ----------
  function hideWhatDoesNothing() {
    form.querySelectorAll("[data-if]").forEach(function (row) {
      const other = answer(row.dataset.if);
      if (other !== undefined) row.hidden = !row.dataset.is.split(" ").includes(other);
    });
  }

  // ---------- Are there enough players? ----------
  function countPlayers() {
    const teams = Number(answer("teams"));
    const facts = competition();
    const box = form.querySelector("[data-capacity]");
    if (!teams || !facts) return;

    form.querySelectorAll('[name="season.roster"]').forEach(function (choice) {
      const shape = facts.shapes[choice.value];
      if (!shape) return;
      const fits = teams <= shape.most;
      choice.disabled = !fits;
      if (!fits && choice.checked) choice.checked = false;
      choice.closest("label").querySelector("[data-spare]").textContent = !fits
        ? "Not enough players for " + teams + " managers."
        : facts.players ? (facts.players - teams * shape.players) + " players stay free." : "";
    });
    if (!answer("season.roster")) {                      // the one that was chosen no longer fits: take the longest that does
      const first = form.querySelector('[name="season.roster"]:not(:disabled)');
      if (first) first.checked = true;
    }

    const shape = facts.shapes[answer("season.roster")];
    if (!box) return;
    box.hidden = !facts.players;
    box.classList.toggle("tight", !shape);
    if (!shape) {
      say(box, "Too many managers", facts.name + " has only " + facts.players + " players.");
    } else {
      const spare = facts.players - teams * shape.players;
      say(box, teams + " managers, " + spare + " spare players",
          facts.name + " has " + facts.players + " players. You use " + teams * shape.players + " of them.");
    }
  }

  function say(box, title, text) {
    const strong = document.createElement("b");
    strong.textContent = title;
    box.replaceChildren(strong, text);
  }

  // Never more teams in the playoffs, or votes against a trade, than there can be.
  function limitByTeams() {
    const teams = Number(answer("teams"));
    const places = form.querySelector('[name="playoffs.teams"]');
    if (!teams) return;
    if (places) {
      let best = 0;
      Array.from(places.options).forEach(function (option) {
        option.disabled = Number(option.value) > teams;
        if (!option.disabled) best = Math.max(best, Number(option.value));
      });
      if (Number(places.value) > teams) places.value = String(best);
    }
    const votes = form.querySelector('[name="trades.veto_votes"]');
    if (votes) {
      votes.dataset.high = Math.max(0, teams - 2);
      if (Number(votes.value) > teams - 2) votes.value = votes.dataset.high;
    }
  }

  function sayHowLong() {
    const box = form.querySelector("[data-length]");
    const facts = competition();
    if (!box || !facts) return;
    const playoffs = answer("season.format") === "points" ? 0 : Math.ceil(Math.log2(Number(answer("playoffs.teams")) || 1));
    box.hidden = false;
    if (!facts.weeks) {
      say(box, "The number of weeks isn't known yet", "They are filled in when the fixtures of " + facts.name + " are published.");
      box.classList.remove("tight");
    } else {
      const regular = facts.weeks - playoffs;
      box.classList.toggle("tight", regular < 1);
      say(box, facts.weeks + (facts.weeks === 1 ? " week" : " weeks"),
          regular < 1 ? "That is too short for these playoffs. Choose fewer teams, or none."
            : playoffs ? regular + " for the table, then " + playoffs + " for the playoffs." : "They all count for the table.");
    }
  }

  // A short cup suits one table for everyone. We only suggest it as long as nobody has chosen for themselves.
  let formatTouched = Boolean(form.querySelector(".ferr"));
  form.addEventListener("change", function (event) {
    if (event.target.name === "season.format") formatTouched = true;
    if (event.target.name === "competition_id" && !formatTouched) suggestFormat();
  });
  function suggestFormat() {
    const better = competition().kind === "league" ? "h2h" : "points";
    form.querySelector('[name="season.format"][value="' + better + '"]').checked = true;
  }

  // ---------- One step at a time ----------
  const steps = Array.from(form.querySelectorAll(".wstep"));
  let now = 0;

  function show(number, moveFocus) {
    now = number;
    steps.forEach(function (step, i) { step.hidden = i !== now; });
    form.querySelector("[data-back]").hidden = now === 0;
    form.querySelector("[data-next]").hidden = now === steps.length - 1;
    form.querySelector("[data-send]").hidden = now !== steps.length - 1;
    if (now < steps.length - 1) form.querySelector("[data-next]").textContent = "Next: " + steps[now + 1].dataset.stepName.toLowerCase();
    form.querySelectorAll(".steps button").forEach(function (button, i) {
      button.classList.toggle("past", i < now);
      if (i === now) button.setAttribute("aria-current", "step"); else button.removeAttribute("aria-current");
    });
    if (moveFocus) {
      scrollTo(0, 0);
      steps[now].querySelector(".wtitle").focus({ preventScroll: true });
    }
  }

  // The browser can't point at a field that is hidden, so each step is checked when somebody leaves it.
  function isFine(step) {
    const wrong = Array.from(step.querySelectorAll("input, select")).find(function (field) { return !field.checkValidity(); });
    if (wrong) wrong.reportValidity();
    return !wrong;
  }

  function goTo(number) {
    for (let i = now; i < number; i += 1) {
      if (!isFine(steps[i])) { if (i !== now) show(i, true); isFine(steps[i]); return; }
    }
    show(number, true);
  }

  function startWizard() {
    const list = form.querySelector(".steps");
    list.hidden = false;
    form.querySelector(".wsum").hidden = false;
    steps.forEach(function (step, i) {
      const button = document.createElement("button");
      const figure = document.createElement("i");
      figure.textContent = i + 1;
      button.type = "button";
      button.append(figure, step.dataset.stepName);
      button.addEventListener("click", function () { goTo(i); });
      list.appendChild(document.createElement("li")).append(button);
    });
    form.querySelector("[data-back]").addEventListener("click", function () { show(now - 1, true); });
    form.querySelector("[data-next]").addEventListener("click", function () { goTo(now + 1); });
    form.addEventListener("keydown", function (event) {  // Enter in a field means "next", not "send it half finished"
      if (event.key === "Enter" && event.target.tagName === "INPUT" && now < steps.length - 1) {
        event.preventDefault();
        goTo(now + 1);
      }
    });
    form.addEventListener("submit", function (event) {
      if (!isFine(steps[now])) event.preventDefault();
    });
    const wrong = steps.findIndex(function (step) { return step.querySelector(".ferr"); });
    show(Math.max(0, wrong), false);
  }

  form.querySelectorAll("[data-show-region]").forEach(function (button) {
    button.addEventListener("click", function () {
      form.querySelectorAll("[data-show-region]").forEach(function (one) { one.setAttribute("aria-pressed", String(one === button)); });
      form.querySelectorAll("[data-region]").forEach(function (row) {
        row.hidden = Boolean(button.dataset.showRegion) && row.dataset.region !== button.dataset.showRegion;
      });
    });
  });

  function summary() {
    if (!form.dataset.wizard && form.dataset.wizard !== "") return;
    const words = function (name) {
      const chosen = form.querySelector('[name="' + name + '"]:checked');
      return chosen ? chosen.closest("label").querySelector("b").textContent : "";
    };
    const put = function (key, text) { form.querySelector('[data-sum="' + key + '"]').textContent = text; };
    put("name", answer("name") || "Your league");
    put("competition", competition() ? competition().name + ". " + competition().dates + "." : "Not chosen yet");
    put("teams", answer("teams") || "");
    put("format", words("season.format"));
    put("roster", words("season.roster"));
  }

  function update() {
    limitByTeams();
    countPlayers();
    hideWhatDoesNothing();
    sayHowLong();
    summary();
  }
  form.addEventListener("change", update);
  form.addEventListener("input", summary);
  if (form.dataset.wizard !== undefined) {
    if (!formatTouched && competition()) suggestFormat();
    startWizard();
  }
  update();
})();
