// The page where a manager chooses a crest. Every form on it also works without this file, see templates/crests/edit.html.
// With it, the large crest shows at once what you choose, one button saves it whatever it is, and a picture is made
// small and square before it is sent.
(function () {
  "use strict";
  const $ = function (id) { return document.getElementById(id); };
  const page = JSON.parse($("crest-data").textContent);
  const build = $("build-form"), upload = $("upload-form"), save = $("save"), file = $("file");
  const kit = page.kit.slice(0, 2);                       // the colour and the first crest
  let picture = null;                                     // the one just chosen: {bitmap, clear}

  // ---------- What is shown ----------
  function show(own) {
    const worn = own ? kit.concat([own]) : kit;
    $("big").innerHTML = Rifty.crest(worn, 124, page);
    document.querySelectorAll("[data-size]").forEach(function (place) {
      place.innerHTML = Rifty.crest(worn, Number(place.dataset.size), page);
    });
    $("big").classList.remove("new");
    void $("big").offsetWidth;                            // so that the browser starts the movement again
    $("big").classList.add("new");
  }

  // From now on Save sends this form, with this in "do"
  function saveSends(form, what) {
    save.setAttribute("form", form.id);
    save.name = what ? "do" : "";                         // the form for a picture says it by itself
    save.value = what;
    save.disabled = false;
  }
  save.disabled = true;                                   // until something is chosen
  $("upload-button").hidden = true;

  // ---------- Ready-made, and the first one ----------
  $("ready").addEventListener("click", function (event) {
    const button = event.target.closest("button");
    if (!button) return;
    event.preventDefault();
    if ("usual" in button.dataset) {
      show(null);
      saveSends(build, "usual");
      say(["The first crest"]);
    } else {
      wear(page.ready[button.dataset.ready]);
    }
    press(button);
  });

  function press(button) {
    document.querySelectorAll(".readys button").forEach(function (one) { one.setAttribute("aria-pressed", String(one === button)); });
  }

  // ---------- Build ----------
  function recipe() {
    const form = new FormData(build);
    const letters = Array.from((form.get("letters") || "").toUpperCase()).filter(function (letter) { return page.crests.letters[letter]; });
    return { frame: form.get("frame"), sign: form.get("sign"), letters: letters.slice(0, 3).join(""),
             colours: [form.get("colour1"), form.get("colour2"), form.get("colour3")] };
  }

  function wear(wanted) {                                 // puts a whole recipe into the form
    ["frame", "sign"].forEach(function (name) { choose(name, wanted[name]); });
    wanted.colours.forEach(function (colour, place) { choose("colour" + (place + 1), colour); });
    build.elements.letters.value = wanted.letters;
    built();
  }

  function choose(name, value) {
    build.querySelectorAll('[name="' + name + '"]').forEach(function (one) { one.checked = one.value === value; });
  }

  function built() {
    const now = recipe();
    build.className = Rifty.crestColours(now.colours).trim();      // so the pieces to choose from have the colours too
    show(now);
    $("alike").hidden = Math.abs(light(now.colours[0]) - light(now.colours[1])) > 0.12;
    saveSends(build, "build");
    press(null);
    say([now.letters.split("").join(" "), page.labels[now.sign], page.labels[now.frame]].concat(
      now.colours.map(function (colour) { return page.labels[colour]; })));
  }
  build.addEventListener("input", built);
  build.elements.letters.addEventListener("blur", function () { this.value = recipe().letters; });

  function light(colour) {                                // how light it looks: 0 is black, 1 is white
    const parts = page.hex[colour].match(/[0-9a-f]{2}/gi).map(function (part) { return parseInt(part, 16) / 255; });
    return 0.3 * parts[0] + 0.59 * parts[1] + 0.11 * parts[2];
  }

  function say(words) { $("say").textContent = words.filter(Boolean).join(", "); }

  // Colours that go together come from the ready-made ones. The frame, the sign and the letters are any.
  $("surprise").addEventListener("click", function () {
    const before = JSON.stringify(recipe());
    let wanted;
    do {
      const lettering = page.initials && Math.random() < 0.35 ? page.initials : "";
      wanted = { frame: any(Object.keys(page.crests.frames)), letters: lettering, colours: any(page.ready).colours,
                 sign: lettering && Math.random() < 0.4 ? "" : any(signs()) };
    } while (JSON.stringify(wanted) === before);
    wear(wanted);
  });

  function any(list) { return list[Math.floor(Math.random() * list.length)]; }

  function signs() {
    return Array.from(build.querySelectorAll('[name="sign"]')).map(function (one) { return one.value; }).filter(Boolean);
  }

  // ---------- Upload ----------
  file.addEventListener("change", async function () {
    problem("");
    picture = null;
    $("cut").hidden = true;
    const chosen = file.files[0];
    if (!chosen) return;
    try {
      const bitmap = await createImageBitmap(chosen);
      picture = { bitmap: bitmap, clear: hasClearParts(bitmap) };
    } catch (error) {
      return problem("This is not a picture that works here. Choose a PNG, a JPEG or a WebP.");
    }
    $("cut").hidden = picture.bitmap.width === picture.bitmap.height;
    fit(picture.clear ? "whole" : "fill");                // a badge with nothing around it must not lose its edges
  });
  $("cut").addEventListener("click", function (event) {
    const button = event.target.closest("[data-cut]");
    if (button && picture) fit(button.dataset.cut);
  });

  async function fit(how) {
    document.querySelectorAll("[data-cut]").forEach(function (one) { one.setAttribute("aria-pressed", String(one.dataset.cut === how)); });
    const small = await makeSmall(picture.bitmap, how, picture.clear);
    if (!small) return problem("This picture can't be made small enough. Try another one.");
    const parcel = new DataTransfer();                    // the file that is sent is the small one
    parcel.items.add(new File([small], "crest", { type: small.type }));
    file.files = parcel.files;
    show({ picture: await asAddress(small) });
    saveSends(upload, "");
    press(null);
    say(["Your picture"]);
  }

  // Drawn again on a canvas, so nothing of the old file is left but what can be seen: not where a photo was taken either
  async function makeSmall(bitmap, how, clear) {
    // A browser that can't write a kind gives a PNG in its place, so the type is compared. Photos are too large as PNG
    const kinds = [["image/webp", 0.92, 512], ["image/webp", 0.75, 512]].concat(
      clear || how === "whole" ? [] : [["image/jpeg", 0.88, 512], ["image/jpeg", 0.7, 512]],
      [["image/png", 1, 512], ["image/png", 1, 320], ["image/png", 1, 200]]);
    for (const [type, quality, size] of kinds) {
      const blob = await draw(bitmap, how, size, type, quality);
      if (blob && blob.type === type && blob.size <= page.most_bytes) return blob;
    }
    return null;
  }

  function draw(bitmap, how, size, type, quality) {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = size;
    const side = how === "fill" ? Math.min(bitmap.width, bitmap.height) : Math.max(bitmap.width, bitmap.height);
    const wide = bitmap.width / side * size, high = bitmap.height / side * size;
    const brush = canvas.getContext("2d");
    brush.imageSmoothingQuality = "high";
    brush.drawImage(bitmap, (size - wide) / 2, (size - high) / 2, wide, high);
    return new Promise(function (done) { canvas.toBlob(done, type, quality); });
  }

  function hasClearParts(bitmap) {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 40;
    const brush = canvas.getContext("2d");
    brush.drawImage(bitmap, 0, 0, 40, 40);
    const dots = brush.getImageData(0, 0, 40, 40).data;
    return dots.some(function (value, place) { return place % 4 === 3 && value < 250; });
  }

  function asAddress(blob) {                              // data: is all that the security rules allow
    return new Promise(function (done) {
      const reader = new FileReader();
      reader.onload = function () { done(reader.result); };
      reader.readAsDataURL(blob);
    });
  }

  function problem(words) {
    $("file-problem").textContent = words;
    $("file-problem").hidden = !words;
    if (words) file.value = "";
  }

  // ---------- One thing at a time ----------
  function tabs(box, name, all, attribute) {
    function open(which) {
      box.querySelectorAll("button").forEach(function (one) { one.setAttribute("aria-pressed", String(one.dataset[name] === which)); });
      all.forEach(function (part) { part.hidden = attribute(part) !== which; });
    }
    box.hidden = false;
    box.addEventListener("click", function (event) {
      const button = event.target.closest("[data-" + name + "]");
      if (button) open(button.dataset[name]);
    });
    return open;
  }
  document.querySelector(".atelier").classList.add("live");
  $("surprise").hidden = false;
  tabs($("ways"), "way", document.querySelectorAll(".cway"), function (part) { return part.id; })($("ways").dataset.first);
  tabs($("parts"), "part", build.querySelectorAll("fieldset"), function (part) { return part.dataset.of; })("frame");
})();
