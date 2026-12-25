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

  // The list for the draft. Sent from here, and then the same page once more: so the search and your place in the
  // list stay. The buttons wait, because the next press has to know what the list looks like after this one.
  let isSending = false;
  document.addEventListener("submit", async function (event) {
    const form = event.target;
    if (!form.elements.before) return;
    event.preventDefault();
    if (isSending) return;
    isSending = true;
    try {
      const answer = await fetch(form.action, { method: "POST", body: new FormData(form), redirect: "manual" });
      if (answer.status >= 400) {                        // for example, you have signed in again in another window
        isSending = false;
        Rifty.toast("Nothing was saved. Reload the page and try again.");
        return;
      }
      location.reload();                                 // the server says at the top whether it was saved
    } catch (problem) {
      isSending = false;
      Rifty.toast("No connection. Nothing was saved.");
    }
  });
})();
