// The Players list. It works without this script: then every filter is a link, and the search is sent with "Show".
// With it nothing has to be loaded again. All rows are in the page already, those that do not match are hidden.
(function () {
  "use strict";

  const pool = document.getElementById("pool");
  if (!pool) return;
  const body = pool.querySelector("tbody");
  const rows = Array.from(body.rows);
  const search = document.getElementById("q");
  const sortBox = document.getElementById("sortby");
  const chosen = { role: pool.dataset.role, who: pool.dataset.who, sort: pool.dataset.sort };
  document.getElementById("show").hidden = true;

  function matches(row) {
    return row.dataset.find.includes(search.value.trim().toLowerCase()) &&
           (!chosen.role || row.dataset.role === chosen.role) &&
           (chosen.who === "all" || row.dataset.free === "1");
  }

  // A row without the number comes last
  function figure(row) {
    const text = row.dataset[chosen.sort];
    return text === "" ? -Infinity : Number(text);
  }

  function show() {
    let found = 0;
    rows.forEach(function (row) {
      row.hidden = !matches(row);
      if (!row.hidden) found += 1;
    });
    document.getElementById("none").hidden = found > 0;
    pool.querySelectorAll("[data-set]").forEach(function (link) {
      if (chosen[link.dataset.set] === link.dataset.value) link.setAttribute("aria-current", "true");
      else link.removeAttribute("aria-current");
    });
    pool.querySelectorAll("[data-col]").forEach(function (head) {
      if (head.dataset.col === chosen.sort) head.setAttribute("aria-sort", "descending");
      else head.removeAttribute("aria-sort");
    });
    sortBox.value = chosen.sort;
    remember();
  }

  function sort() {
    rows.sort(function (a, b) {
      const one = figure(a), other = figure(b);
      if (one === other) return a.dataset.find < b.dataset.find ? -1 : 1;
      return other - one;
    });
    body.append.apply(body, rows);
  }

  // The address says what you see, so that going back to the list brings it back as it was
  function remember() {
    const address = new URL(location.href);
    const values = { q: search.value.trim(), role: chosen.role, who: chosen.who, sort: chosen.sort };
    Object.keys(values).forEach(function (name) {
      if (values[name]) address.searchParams.set(name, values[name]);
      else address.searchParams.delete(name);
      const field = pool.querySelector('input[type="hidden"][name="' + name + '"]');
      if (field) field.value = values[name];
    });
    history.replaceState(null, "", address);
  }

  pool.addEventListener("click", function (event) {
    const link = event.target.closest("[data-set]");
    if (!link || event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    chosen[link.dataset.set] = link.dataset.value;
    if (link.dataset.set === "sort") sort();
    show();
  });
  sortBox.addEventListener("change", function () { chosen.sort = sortBox.value; sort(); show(); });
  search.addEventListener("input", show);
  search.form.addEventListener("submit", function (event) { event.preventDefault(); search.blur(); });

  // The list for the draft. Each press is sent from here, and when all are saved the page is loaded once more: so
  // the search and your place in the list stay. Presses made while one is being saved wait for their turn.
  // Each has to say what the list looked like before it. The server refuses it if that is not so.
  const waiting = [];
  let list = null;                                         // as it is after all presses that were sent
  let changes = 0;                                         // how often it had changed by then, as the server counts
  let isSending = false;
  let address = "";

  document.addEventListener("submit", function (event) {
    const form = event.target;
    if (!form.elements.before) return;
    event.preventDefault();
    address = form.action;
    waiting.push(new FormData(form));
    if (form.elements.do.value !== "earlier") {            // up can be pressed twice, the others make no sense twice
      form.querySelector("button").disabled = true;
    }
    Rifty.toast("Saving your list");
    if (!isSending) sendAll();
  });

  async function sendAll() {
    isSending = true;
    while (waiting.length) {
      const press = waiting.shift();
      if (list === null) {
        list = press.get("before").split(",").filter(Boolean);
        changes = Number(press.get("list_no"));
      }
      press.set("before", list.join(","));
      press.set("list_no", changes);
      const problem = await sendOne(press);
      if (problem) {
        stop(problem);
        return;
      }
      const after = afterPress(list, press.get("item"), press.get("do"));
      if (after.join() !== list.join()) changes += 1;
      list = after;
      if (!waiting.length) await new Promise(function (go) { setTimeout(go, 300); });   // one more press may follow
    }
    location.reload();                                     // the server says at the top whether it was saved
  }

  // What went wrong, as a sentence, or "" if the server has it
  async function sendOne(press) {
    try {
      const answer = await fetch(address, { method: "POST", body: press, redirect: "manual", keepalive: true });
      return answer.status >= 400 ? "Not saved. Reload the page and try again." : "";   // signed in again elsewhere, for example
    } catch (problem) {
      return "No connection. Your last change was not saved.";
    }
  }

  function stop(problem) {
    waiting.length = 0;
    isSending = false;
    document.querySelectorAll("form button:disabled").forEach(function (button) { button.disabled = false; });
    Rifty.toast(problem);
  }

  // The same as _changed() in blueprints/players.py
  function afterPress(items, item, what) {
    const others = items.filter(function (one) { return one !== item; });
    if (what === "add") return others.concat(item);
    if (what === "remove") return others;
    const place = Math.max(0, items.indexOf(item) - 1);
    return others.slice(0, place).concat(item, others.slice(place));
  }
})();
