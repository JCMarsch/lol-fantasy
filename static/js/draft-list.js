// My list: who I want, best first. It stands in the lobby and in the room, and both are drawn here.
// Order it with the arrows or by dragging. Every change is sent at once. Load it after draft-sheets.js.
(function () {
  "use strict";
  const Draft = window.Draft;
  const facts = Draft.facts;
  const esc = Rifty.esc;

  // ---------- Drawing ----------
  function status() {
    if (Draft.list_status === "saving") return '<span class="saved">Saving</span>';
    if (Draft.list_status === "failed") return '<span class="saved fail">Not saved</span>';
    return '<span class="saved ok">Saved</span>';
  }

  // number: their place, or null for somebody who is skipped, who has no place and cannot be moved.
  function row(key, number, how_many, words) {
    const name = Draft.name(key), can_move = number !== null && how_many > 1;
    let buttons = "";
    if (can_move) buttons = arrow("up", key, name, number === 0) + arrow("down", key, name, number === how_many - 1);
    return '<li data-list-row="' + key + '"' + (can_move ? ' class="can-move"' : "") + ">" +
      '<span class="rank">' + (number === null ? "" : number + 1) + "</span>" + Draft.mini(key, 58) +
      "<span><b>" + name + "</b><small>" + words + '</small></span><span class="ops">' + buttons +
      '<button type="button" data-do="unlist" data-key="' + key + '" data-k="unlist-' + key + '"' +
      ' aria-label="Remove ' + name + ' from your list">' + Draft.icon("x") + "</button></span></li>";
  }

  function arrow(way, key, name, disabled) {
    return '<button type="button" data-do="' + way + '" data-key="' + key + '" data-k="' + way + "-" + key + '"' +
      ' aria-label="Move ' + name + " " + way + '"' + (disabled ? " disabled" : "") + ">" +
      Draft.icon(way === "up" ? "up" : "dn") + "</button>";
  }

  // What is in the box: a warning if it is not saved, then those who count, then those who don't any more.
  function listHtml() {
    const live = facts.liveList(), skipped = facts.skipped();
    let html = "";
    if (Draft.list_status === "failed") {
      html += '<div class="qbad"><span><b>This order is only on this device.</b> ' +
        (Draft.list_why ? esc(Draft.list_why) : "It is sent again as soon as there is a connection.") + "</span>" +
        '<button type="button" class="btn" data-do="try-now" data-k="try-list">Try now</button></div>';
    }
    if (live.length) {
      html += '<ol class="q-list">' + live.map(function (key, number) {
        const person = facts.person(key);
        return row(key, number, live.length, facts.roleWord(person.role) + ", " + facts.points(person.points));
      }).join("") + "</ol>";
    } else {
      html += '<div class="empty"><b>' + (skipped.length ? "Nobody on your list fits any more" : "Your list is empty") + "</b>" +
        "<p>Your suggested pick is the best projected player who fits.</p></div>";
    }
    if (skipped.length) {
      html += '<h3 class="qz">Skipped</h3><ul class="q-list dim">' + skipped.map(function (key) {
        return row(key, null, 0, esc(whySkipped(key)));
      }).join("") + "</ul>";
    }
    return html;
  }

  function whySkipped(key) {
    const owner = facts.ownerOf(key);
    return owner ? "Picked by " + facts.who(owner) : facts.whyNot(key) || "Doesn't fit now";
  }

  // ---------- Changing it ----------
  function add(key, first) {
    const rest = Draft.myList().filter(function (one) { return one !== key; });
    Draft.setList(first ? [key].concat(rest) : rest.concat(key));
    Draft.say(facts.person(key).name + (first ? " is 1st on your list." : " is on your list."));
  }

  function remove(key) {
    Draft.setList(Draft.myList().filter(function (one) { return one !== key; }));
    Draft.say(facts.person(key).name + " is off your list.");
  }

  function toggle(key) {
    if (Draft.myList().includes(key)) remove(key);
    else add(key);
  }

  // Puts somebody at another place among those who count. Those who are skipped keep their places in between: if a pick
  // is taken back, they stand where you had put them.
  function moveTo(key, place) {
    const order = facts.liveList().filter(function (one) { return one !== key; });
    order.splice(place, 0, key);
    const live = facts.liveList();
    let next = 0;
    Draft.setList(Draft.myList().map(function (one) {
      if (!live.includes(one)) return one;
      next += 1;
      return order[next - 1];
    }));
    Draft.say(facts.person(key).name + " is now " + facts.ordinal(place + 1) + " on your list.");
  }

  function moveBy(key, steps) {
    moveTo(key, facts.liveList().indexOf(key) + steps);
  }

  // ---------- Dragging ----------
  // Hold a row, by its picture or its name, and move it. On a phone you hold it for a moment first, so that the page can
  // still be scrolled by its list.
  let drag = null;                                        // {key, row, from_y, place, on}

  function startDrag(event) {
    const row = event.target.closest(".can-move");
    if (!row || event.button || event.target.closest("button")) return;
    drag = { key: row.dataset.listRow, row: row, from_y: event.clientY, on: false, pointer: event.pointerId };
    if (event.pointerType === "mouse") return;
    drag.timer = setTimeout(liftRow, 220);
  }

  function liftRow() {
    if (!drag) return;
    drag.on = true;
    drag.row.classList.add("lifted");
    drag.list = drag.row.parentNode;
    drag.height = drag.row.offsetHeight;
    drag.from = Array.from(drag.list.children).indexOf(drag.row);
    drag.place = drag.from;
    if (drag.row.setPointerCapture) drag.row.setPointerCapture(drag.pointer);
  }

  function moveDrag(event) {
    if (!drag) return;
    const way = event.clientY - drag.from_y;
    if (!drag.on) {
      if (Math.abs(way) < 6) return;
      if (event.pointerType !== "mouse") return dropDrag();   // they scroll
      liftRow();
    }
    event.preventDefault();
    const last = drag.list.children.length - 1;
    drag.place = Math.max(0, Math.min(last, drag.from + Math.round(way / drag.height)));
    drag.row.style.setProperty("--drag", way + "px");
    Array.from(drag.list.children).forEach(function (row, number) {       // the others make room
      if (row === drag.row) return;
      const up = number > drag.from && number <= drag.place, down = number < drag.from && number >= drag.place;
      row.style.setProperty("--drag", (up ? -drag.height : down ? drag.height : 0) + "px");
    });
  }

  function dropDrag(event) {
    if (!drag) return;
    clearTimeout(drag.timer);
    const done = drag;
    drag = null;
    if (!done.on) return;
    done.row.classList.remove("lifted");
    Array.from(done.list.children).forEach(function (row) { row.style.removeProperty("--drag"); });
    if (event && event.type === "pointerup" && done.place !== done.from) moveTo(done.key, done.place);
    else Draft.draw();
  }

  document.addEventListener("pointerdown", startDrag);
  document.addEventListener("pointermove", moveDrag);
  document.addEventListener("pointerup", dropDrag);
  document.addEventListener("pointercancel", dropDrag);
  document.addEventListener("touchmove", function (event) { if (drag && drag.on) event.preventDefault(); },
    { passive: false });
  document.addEventListener("contextmenu", function (event) { if (drag && drag.on) event.preventDefault(); });

  Draft.actions = Object.assign(Draft.actions || {}, {
    up: function (button) {
      const key = button.dataset.key;
      Draft.view.keyboard_next = ["up-" + key, "down-" + key];      // at the top "up" is switched off
      moveBy(key, -1);
    },
    down: function (button) {
      const key = button.dataset.key;
      Draft.view.keyboard_next = ["down-" + key, "up-" + key];
      moveBy(key, 1);
    },
    unlist: function (button) {
      const shown = facts.liveList().concat(facts.skipped()), place = shown.indexOf(button.dataset.key);
      const next = shown[place + 1] || shown[place - 1];
      Draft.view.keyboard_next = ["unlist-" + next, "add-players"];
      remove(button.dataset.key);
    },
    toggle: function (button) { toggle(button.dataset.key); },
    first: function (button) {
      add(button.dataset.key, true);
      Draft.closeSheet();
      Rifty.toast(facts.person(button.dataset.key).name + " is now 1st on your list");
    }
  });
  Object.assign(Draft,
    { listHtml: listHtml, listStatus: status, isDragging: function () { return Boolean(drag && drag.on); } });
})();
