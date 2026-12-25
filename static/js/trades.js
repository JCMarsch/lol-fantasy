// The page "Build a trade". It works without this script: then you see what is wrong after pressing Send offer.
// With it, the server is asked after every tick what the trade would do, and the bar at the foot shows the answer.
(function () {
  "use strict";

  const choice = document.getElementById("with");
  if (choice) {
    choice.form.querySelector("button").hidden = true;    // choosing somebody shows their team at once
    choice.addEventListener("change", function () { if (choice.value) choice.form.submit(); });
  }

  const form = document.getElementById("builder");
  if (!form) return;
  const verdict = document.getElementById("verdict");
  let asked = 0;                                         // an answer that comes too late is thrown away

  function ticked(name) {
    return Array.from(form.querySelectorAll('input[name="' + name + '"]:checked'), function (box) { return box.value; });
  }

  async function check() {
    asked += 1;
    const number = asked;
    let answer;
    try {
      answer = await Rifty.send(form.dataset.check, { with: form.elements.with.value, give: ticked("give"), get: ticked("get") });
    } catch (problem) {
      answer = { title: "Can't check it", say: problem.message };
    }
    if (number !== asked) return;
    verdict.querySelector("b").textContent = answer.title;
    verdict.querySelector("span").textContent = answer.say;
  }

  form.addEventListener("change", function (event) {
    if (event.target.type === "checkbox") check();
  });
})();
