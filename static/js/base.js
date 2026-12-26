// Small things every page needs. Pages can be read, and every form can be sent, without it.
// Other scripts use what is at the end: Rifty.send(), Rifty.toast(), Rifty.applyVars().
(function () {
  "use strict";

  // The security rules forbid style="..." in a page. A page that needs a worked-out number for its
  // layout writes data-vars="--ln:12;--h:40" instead, and this puts the values on the element.
  function applyVars(root) {
    root.querySelectorAll("[data-vars]").forEach(function (element) {
      element.dataset.vars.split(";").forEach(function (pair) {
        const colon = pair.indexOf(":");
        if (colon > 0) {
          element.style.setProperty(pair.slice(0, colon).trim(), pair.slice(colon + 1).trim());
        }
      });
    });
  }

  let toastTimer;
  function toast(message) {
    const box = document.getElementById("toast");
    if (!box) return;
    box.textContent = message;               // never innerHTML: a message can contain a team's name
    box.classList.add("on");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { box.classList.remove("on"); }, 4000);
  }

  // Sends one change to the server and gives back its answer as an object. If the server refuses, or
  // cannot be reached, it throws an Error with a sentence for the user in .message, the number in .status
  // and everything the server said in .answer. (The draft writes a short code in "error" and the sentence
  // in "message". All other pages write the sentence in "error".)
  async function send(address, data) {
    let answer;
    try {
      answer = await fetch(address, {
        method: "POST",
        headers: {
          "Accept": "application/json",
          "Content-Type": "application/json",
          "X-CSRFToken": document.querySelector('meta[name="csrf-token"]').content
        },
        body: JSON.stringify(data || {})
      });
    } catch (problem) {
      throw withStatus("No connection. Nothing was saved.", 0);
    }
    const content = await answer.json().catch(function () { return {}; });
    if (!answer.ok) throw withStatus(content.message || content.error || "That didn't work. Try again.", answer.status, content);
    return content;
  }

  function withStatus(message, status, answer) {
    const error = new Error(message);
    error.status = status;
    error.answer = answer || {};
    return error;
  }

  // <button data-open="leagues"> opens <dialog id="leagues">. data-close closes the dialog it is in.
  document.addEventListener("click", function (event) {
    const opener = event.target.closest("[data-open]");
    if (opener) {
      document.getElementById(opener.dataset.open).showModal();
      return;
    }
    const closer = event.target.closest("[data-close]");
    if (closer) {
      closer.closest("dialog").close();
      return;
    }
    if (event.target.tagName === "DIALOG") closeIfOutside(event);
  });

  function closeIfOutside(event) {
    const box = event.target.getBoundingClientRect();
    const inside = event.clientX >= box.left && event.clientX <= box.right &&
                   event.clientY >= box.top && event.clientY <= box.bottom;
    if (!inside) event.target.close();
  }

  // The buttons beside a number in a form: data-step="0.5" adds that much, data-step="-0.5" takes it off.
  document.addEventListener("click", function (event) {
    const button = event.target.closest(".stepper [data-step]");
    if (!button) return;
    const field = button.parentNode.querySelector("input");
    const wanted = (Number(field.value.replace(",", ".")) || 0) + Number(button.dataset.step);
    const allowed = Math.min(Number(field.dataset.high), Math.max(Number(field.dataset.low), wanted));
    field.value = Number(allowed.toFixed(2));          // 0.1 + 0.2 is not quite 0.3 for a computer
    field.dispatchEvent(new Event("change", { bubbles: true }));
  });

  // A new account starts in the time zone of the person's own device.
  document.querySelectorAll("[data-time-zone]").forEach(function (field) {
    field.value = field.value || Intl.DateTimeFormat().resolvedOptions().timeZone || "";
  });

  // The header lies on the scene at the head of the page. Once words come up behind it, it needs a ground (ground.css).
  // On a narrow phone the pages of a league do not fit beside each other, and they fade out on the side where there are more.
  function watchTheHeader() {
    document.body.classList.toggle("at-top", window.scrollY < 12);
  }
  const row = document.querySelector(".sub");
  function measureTheRow() {
    if (!row) return;
    row.classList.toggle("more-l", row.scrollLeft > 4);
    row.classList.toggle("more-r", row.scrollLeft + row.clientWidth < row.scrollWidth - 4);
  }
  window.addEventListener("scroll", watchTheHeader, { passive: true });
  window.addEventListener("resize", measureTheRow);
  if (row) row.addEventListener("scroll", measureTheRow, { passive: true });
  if (document.fonts) document.fonts.ready.then(measureTheRow);
  watchTheHeader();
  measureTheRow();

  applyVars(document);
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/static/sw.js").catch(function () {});   // nothing depends on it, so no message
  }

  window.Rifty = { send: send, toast: toast, applyVars: applyVars };
})();
