// The draft room and the server: what is asked, what is sent, and what may be called saved.
//
// The server decides everything. This file keeps its last answer in Draft.state, and beside it only what the person has
// asked for and the server has not confirmed yet: a tap on a player, a Lock in, a new order of the list. Those are shown
// at once, but never as "Saved" before the server has answered.
//
//   draft-talk.js     this file. The others are loaded after it, in this order:
//   draft-facts.js    answers from the state: who is up, who fits, how many are left
//   draft-sheets.js   tools for drawing: filling one box, windows, sound, and what a screen reader is told
//   draft-list.js     my list
//   draft-lobby.js    before the draft
//   draft-admin.js    what only the commissioner can do
//   draft-stage.js    the clock, the suggested pick, news and the line-up
//   draft-panes.js    the players who are left, my list, my team and the board
//   draft-windows.js  somebody else instead, one player, and leaving
//   draft-moment.js   when your pick is in, and the end
//   draft.js          puts it together, and starts everything
(function () {
  "use strict";
  const page = JSON.parse(document.getElementById("draft-data").textContent);
  const PATIENCE = 5000;                       // so many ms without an answer mean that contact is lost
  const TRY_AGAIN = 2000;                      // what was not saved is sent again, but not more often than this
  const LET_GO = 1000;                         // a newer tap waits this long for the answer about the older one

  // Everything that the drawing reads. Only this file changes it.
  const Draft = {
    page: page,
    state: page.state,
    people: {},                                // {"player:7": name, role, points, look, ...}
    here: page.state.here,                     // the teams that are in the room
    offline: false,
    checking: false,                           // just woken up, and the first answer is not here yet
    stopped: "",                               // "signed_out" or "gone": asking again makes no sense
    tap: null,                                 // {key, turn, status: "saving" or "failed", why} a player selected on your turn
    lost: null,                                // the last tap that was too late: {key, turn}
    lock: null,                                // {key, turn, token, status: "sending" or "failed"} a Lock in under way
    list: null,                                // a new order of my list that the server does not have yet
    list_status: "saved",                      // or "saving", or "failed"
    list_why: ""                               // what the server had against it. Empty if it was not reached
  };

  const listeners = { change: [], news: [], trouble: [], saved: [] };

  // Draft.on("change", draw) after anything new. "news" also gets the state before and after. "trouble" gets a sentence,
  // and "saved" the player whom the server now has as your choice.
  function on(what, listener) {
    listeners[what].push(listener);
  }

  function tell(what, first, second) {
    listeners[what].forEach(function (listener) { listener(first, second); });
  }

  // The server writes ["player", 7]. Here it is "player:7", which can be compared and looked up.
  function keyOf(item) {
    return item ? item[0] + ":" + item[1] : null;
  }

  function itemOf(key) {
    const parts = key.split(":");
    return [parts[0], Number(parts[1])];
  }

  // How many ms ago something was. A phone can put its own clock right at any time. If it goes back, the answer would be
  // below 0 and everything that waits would wait for minutes, so then it counts as long ago.
  function since(moment) {
    const ms = Date.now() - moment;
    return ms < 0 ? Infinity : ms;
  }

  // ---------- One question, one answer ----------
  function address(path) {
    if (!page.draft) return page.address + path;
    return page.address + path + (path.includes("?") ? "&" : "?") + "draft=" + page.draft;
  }

  function trouble(message, status, answer) {
    const error = new Error(message);
    error.status = status;                     // 0: the server was not reached, so we don't know whether it was done
    error.code = answer && answer.error;
    return error;
  }

  // Sends something and takes in the answer. Without a body it only asks. Throws an Error if it was not done.
  async function ask(path, body, stopper) {
    stopper = stopper || new AbortController();
    const patience = setTimeout(function () { stopper.abort(); }, PATIENCE);
    const sent_at = Date.now();
    const options = { cache: "no-store", signal: stopper.signal, headers: { "Accept": "application/json" } };
    if (body) {
      options.method = "POST";
      options.body = JSON.stringify(body);
      options.headers["Content-Type"] = "application/json";
      options.headers["X-CSRFToken"] = document.querySelector('meta[name="csrf-token"]').content;
    }
    let reply, answer;
    try {
      reply = await fetch(address(path), options);
      answer = await reply.json();
    } catch (problem) {                        // no network, too slow, or an error page of something in between
      throw trouble("No connection.", 0);
    } finally {
      clearTimeout(patience);
    }
    if (reply.status >= 500) throw trouble("The server has a problem.", 0);
    if (reply.status === 401 || (answer.error === "no_such_draft" && !body)) {
      Draft.stopped = reply.status === 401 ? "signed_out" : "gone";
      tell("change");
    } else if (reply.status === 404 && !body) {      // not our own words: something else answers while the site restarts
      throw trouble("No connection.", 0);
    }
    hear(answer.state || answer, sent_at);
    if (!reply.ok) throw trouble(answer.message || answer.error || "That didn't work. Try again.", reply.status, answer);
    return answer;
  }

  // ---------- The clock ----------
  // The time left comes from the server's clock. offset is how far this device's own clock is from it. The server read
  // its clock some time between our question and its answer, so any offset inside that span is as good as another, and
  // we keep the one we have. Then the seconds on the screen don't jump with every answer.
  let offset = page.state.now - Date.now();
  let measured = false;

  function setClock(server_time, sent_at, heard_at) {
    const lowest = server_time - heard_at, highest = server_time - sent_at;
    if (measured && offset >= lowest && offset <= highest) return;
    offset = (lowest + highest) / 2;
    measured = true;
  }

  function serverTime() {
    return Date.now() + offset;
  }

  // Milliseconds for this pick, below 0 when it is over, or null without a clock.
  function timeLeft() {
    if (Draft.state.status === "paused") return Draft.state.paused_ms;
    if (Draft.state.status !== "running" || Draft.state.deadline_ms === null) return null;
    return Draft.state.deadline_ms - serverTime();
  }

  // ---------- Taking in an answer ----------
  let newest = page.state.now;                 // the server's time of the newest answer
  let last_heard = Date.now();

  function hear(news, sent_at) {
    if (typeof news.now !== "number") return;
    last_heard = Date.now();
    Draft.offline = Draft.checking = false;
    if (news.id && news.id !== Draft.state.id) return;   // a practice draft that was just made. It has its own page
    setClock(news.now, sent_at, last_heard);
    if (news.now >= newest) {
      newest = news.now;
      Draft.here = news.here;
    }
    if ("status" in news && isNotOlder(news)) take(news);
    else tell("change");
    sendAgain();
  }

  // Answers can overtake each other. Both numbers only ever grow, so an older one is recognised and ignored.
  function isNotOlder(news) {
    return news.version >= Draft.state.version && (news.mine || 0) >= (Draft.state.mine || 0);
  }

  function take(news) {
    const before = Draft.state;
    Draft.state = news;
    const turn_is_over = function (wish) {
      return wish && (wish.turn !== news.turn_no || news.status === "complete" || news.status === "cancelled");
    };
    if (turn_is_over(Draft.tap)) {
      Draft.lost = Draft.tap;
      Draft.tap = null;
    }
    if (turn_is_over(Draft.lock)) Draft.lock = null;
    if (turn_is_over(confirmed)) confirmed = null;
    if (before.turn_no !== news.turn_no) {
      given_up = [];
      tapped = [];
    }
    if (Draft.helping && Draft.helping.turn !== news.turn_no) Draft.helping = null;
    bringBackTheNewerTap();
    tell("news", before, news);
    tell("change");
  }

  // ---------- Asking for news ----------
  let asking = null, misses = 0, next_time;

  async function poll() {
    clearTimeout(next_time);
    const mine = asking = new AbortController();
    const known = Draft.state.mine === null ? "" : "&mine=" + Draft.state.mine;
    try {
      await ask("/state?v=" + Draft.state.version + known, null, mine);
      misses = 0;
    } catch (problem) {
      if (!problem.status && asking === mine) misses += 1;
    }
    if (asking !== mine) return;               // woken up in the meantime: another one is under way
    asking = null;
    if (!Draft.stopped) next_time = setTimeout(poll, pauseBetween());
  }

  function pauseBetween() {
    const state = Draft.state, left = timeLeft();
    if (misses) return Math.min(5000, misses * 1000);
    if (state.status === "complete" || state.status === "cancelled") return 10000;
    if (state.status === "running" && left !== null && left <= 0) return 400;
    const mine_soon = [state.order[state.turn_no - 1], state.order[state.turn_no]].includes(page.me);
    if (mine_soon && state.status === "running") return 1000;
    if (document.hidden) return 10000;
    return state.status === "lobby" ? 3000 : 2000;
  }

  // The phone was locked, or another app was open, or the network is back. Ask at once: anything may have happened.
  function wakeUp() {
    if (document.hidden || Draft.stopped) return;
    if (asking) asking.abort();
    Draft.checking = since(last_heard) > 2 * PATIENCE;
    poll();
    tell("change");
  }
  document.addEventListener("visibilitychange", wakeUp);
  window.addEventListener("pageshow", wakeUp);
  window.addEventListener("online", wakeUp);

  setInterval(function () {
    const lost = misses > 0 && since(last_heard) > PATIENCE;
    if (lost === Draft.offline) return;
    Draft.offline = lost;
    if (lost) Draft.checking = false;
    tell("change");
  }, 250);

  // After every answer: whatever did not get through before is sent once more.
  function sendAgain() {
    dropWhatIsOutOfDate();
    const long_enough = function (wish) { return since(wish.tried) > TRY_AGAIN; };
    if (Draft.tap && Draft.tap.status === "failed" && Draft.state.status === "running" && long_enough(Draft.tap)) saveTap();
    if (Draft.lock && Draft.lock.status === "failed" && long_enough(Draft.lock)) sendLock();
    if (Draft.list && Draft.list_status === "failed" && since(list_tried) > TRY_AGAIN) saveList();
  }

  // Something may have happened since the tap that did not get through. Then sending it again would undo what is newer.
  function dropWhatIsOutOfDate() {
    const wish = [Draft.lock, Draft.tap].find(function (one) { return one && one.status === "failed"; });
    if (!wish) return;
    const has = keyOf(Draft.state.chosen);
    if (has && has !== wish.key && has !== wish.before && !tapped.includes(has)) {
      Draft.lock = Draft.tap = null;
      tell("trouble", "You chose " + Draft.facts.person(has).name + " on another device, so " +
        Draft.facts.person(wish.key).name + " was not sent again.");
    } else if (wish === Draft.lock && Draft.state.feed.some(function (line) {
      return line.kind === "undo" && line.version > wish.version;
    })) {
      Draft.lock = null;                       // it had worked, and then the commissioner undid it
      tell("trouble", "The commissioner took that pick back. It's your turn again.");
    }
  }

  // These answers are final. After any other one the tap may still succeed later.
  const FINAL = ["turn_passed", "not_your_turn", "taken", "not_available", "no_slot", "would_strand_a_team",
                 "complete", "cancelled", "lobby", "not_in_this_draft"];

  // ---------- Selecting a player on your turn ----------
  // One request at a time. If you tap somebody else in the meantime, that one goes out next, and an answer about an older
  // tap never undoes a newer one. In the last seconds nobody can wait for a slow answer, so the older one is given up soon.
  let tap_is_on_its_way = false;
  let sent_tap = null, tap_stopper = null;     // the one that is on its way, and how to give it up

  setInterval(function () {
    if (tap_is_on_its_way && Draft.tap && Draft.tap !== sent_tap && since(sent_tap.tried) > LET_GO) tap_stopper.abort();
  }, 250);
  let confirmed = null;                        // {key, turn}: what the server has said yes to
  let given_up = [];                           // taps whose answer never came. They may still reach the server
  let tapped = [];                             // everybody sent from this page in this turn

  function choose(key) {
    if (Draft.lock && Draft.lock.status === "sending") return;
    Draft.lock = null;                         // you changed your mind about a Lock in that did not get through
    Draft.lost = null;
    Draft.tap = newTap(key);
    tell("change");
    saveTap();
  }

  // before: whom the server had at that moment. If it is somebody else later, another device has been faster.
  function newTap(key) {
    return { key: key, turn: Draft.state.turn_no, before: keyOf(Draft.state.chosen), status: "saving", why: "", tried: 0 };
  }

  async function saveTap() {
    if (tap_is_on_its_way || !Draft.tap) return;
    tap_is_on_its_way = true;
    const sent = sent_tap = Draft.tap;
    tap_stopper = new AbortController();
    sent.status = "saving";
    sent.tried = Date.now();
    tapped.push(sent.key);
    tell("change");
    try {
      await ask("/choose", { turn: sent.turn, item: itemOf(sent.key) }, tap_stopper);
      confirmed = { key: sent.key, turn: sent.turn };
      given_up = given_up.filter(function (key) { return key !== sent.key; });
      if (Draft.tap === sent) {                          // the server's own answer now says the same
        Draft.tap = null;
        tell("saved", sent.key);
      }
      bringBackTheNewerTap();                            // unless an older tap was faster than this answer
    } catch (problem) {
      if (!problem.status) given_up.push(sent.key);
      if (Draft.tap === sent) {
        if (FINAL.includes(problem.code)) {
          Draft.tap = null;
          tell("trouble", problem.message);
        } else {
          sent.status = "failed";
          sent.why = problem.status ? problem.message : "";
        }
      }
    }
    tap_is_on_its_way = false;
    tell("change");
    if (Draft.tap && Draft.tap.status === "saving") saveTap();
  }

  // A slow request that we had given up can still arrive, after the newer one. Then the server has the older player, and
  // we send the newer one again. A player selected on your other device is not one of ours, so that one stays.
  function bringBackTheNewerTap() {
    const has = keyOf(Draft.state.chosen);
    if (Draft.tap || !confirmed || has === confirmed.key || !given_up.includes(has)) return;
    given_up = given_up.filter(function (key) { return key !== has; });
    Draft.tap = newTap(confirmed.key);
    setTimeout(saveTap, 0);
  }

  // ---------- Lock in ----------
  // The token is made once for each tap. If the answer gets lost the same token is sent again, and the server knows it.
  function lockIn(key) {
    if (Draft.lock && Draft.lock.status === "sending") return;
    Draft.lock = { key: key, turn: Draft.state.turn_no, before: keyOf(Draft.state.chosen), version: Draft.state.version,
                   token: newToken(), status: "sending", tried: 0 };
    sendLock();
  }

  let lock_is_on_its_way = false;

  async function sendLock() {
    if (lock_is_on_its_way || !Draft.lock) return;
    lock_is_on_its_way = true;
    const sent = Draft.lock;
    sent.status = "sending";
    sent.tried = Date.now();
    tell("change");
    try {
      await ask("/pick", { turn: sent.turn, item: itemOf(sent.key), token: sent.token });
      if (Draft.lock === sent) Draft.lock = null;
    } catch (problem) {
      if (Draft.lock === sent && problem.status) {
        Draft.lock = null;
        tell("trouble", problem.message);
      } else {
        sent.status = "failed";
      }
    }
    lock_is_on_its_way = false;
    tell("change");
    // Two picks in a row: the second Lock in was tapped while the answer to the first one was still on its way.
    if (Draft.lock && Draft.lock !== sent && Draft.lock.status === "sending") sendLock();
  }

  function newToken() {
    const numbers = crypto.getRandomValues(new Uint32Array(4));
    return Array.from(numbers).map(function (number) { return number.toString(36); }).join("-");
  }

  // ---------- My list ----------
  // `before` tells the server which list we started from. If another device has changed it since, nothing is saved and
  // that newer list is shown.
  let list_is_on_its_way = false, list_before = null, list_tried = 0;
  let lost_lists = [];                         // sent, but no answer came. The server may have them

  function serverList() {
    return (Draft.state.queue || []).map(function (entry) { return keyOf(entry.item); });
  }

  function myList() {
    return Draft.list || serverList();
  }

  function setList(keys) {
    if (!Draft.list) list_before = serverList();
    Draft.list = keys;
    Draft.list_status = "saving";
    tell("change");
    saveList();
  }

  async function saveList() {
    if (list_is_on_its_way || !Draft.list) return;
    list_is_on_its_way = true;
    list_tried = Date.now();
    Draft.list_status = "saving";
    const sent = Draft.list;
    try {
      const answer = await ask("/queue", { items: sent.map(itemOf), before: list_before.map(itemOf) });
      const left_out = answer.not_saved.map(function (entry) { return keyOf(entry.item); });
      list_before = sent.filter(function (key) { return !left_out.includes(key); });
      lost_lists = [];
      if (Draft.list === sent) {
        Draft.list = null;
        Draft.list_status = "saved";
      }
      if (answer.not_saved.length) tell("trouble",
        "Somebody on your list can't be drafted in this league any more, so they are off it.");
    } catch (problem) {
      const on_server = JSON.stringify(serverList());
      if (problem.code === "changed_on_another_device" && lost_lists.includes(on_server)) {
        list_before = serverList();            // that was us: only the answer had got lost. So it goes again
        lost_lists = [];
      } else if (problem.code === "changed_on_another_device" || FINAL.includes(problem.code)) {
        Draft.list = null;
        Draft.list_status = "saved";
        tell("trouble", problem.message);
      } else {
        if (!problem.status) lost_lists.push(JSON.stringify(sent));
        Draft.list_status = "failed";
        Draft.list_why = problem.status ? problem.message : "";
      }
    }
    list_is_on_its_way = false;
    tell("change");
    if (Draft.list && Draft.list_status === "saving") saveList();
  }

  // ---------- The players ----------
  function setPeople(everybody) {
    everybody.forEach(function (person) { Draft.people[person.key] = person; });
    Draft.best_first = everybody.map(function (person) { return person.key; });
  }

  // When the draft starts the projections are fixed, and somebody may have been added in the last minutes.
  async function fetchPeople() {
    try {
      setPeople((await ask("/players")).players);
      tell("change");
    } catch (problem) {
      if (!Draft.stopped) setTimeout(fetchPeople, 3000);
    }
  }

  function tryNow() {
    [Draft.tap, Draft.lock].forEach(function (wish) { if (wish) wish.tried = 0; });
    list_tried = 0;
    if (asking) asking.abort();
    poll();
  }

  setPeople(page.people);
  window.Draft = Object.assign(Draft, {
    on: on, ask: ask, keyOf: keyOf, itemOf: itemOf, timeLeft: timeLeft, serverTime: serverTime, newToken: newToken, since: since,
    choose: choose, lockIn: lockIn, myList: myList, setList: setList, fetchPeople: fetchPeople, tryNow: tryNow, start: poll
  });
})();
