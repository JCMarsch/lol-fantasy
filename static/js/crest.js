// Draws a team's crest in the browser, the same as crest() in helpers.py and drawing() in crests.py do for a page.
// If you change one of the two, change the other: tests/browser/test_crests.py compares them.
(function () {
  "use strict";

  // kit: ["blue", "tally"], and with a crest of its own a third part: a recipe, or {picture: address}.
  // files: {icons, shield, crests}, as _draft_page.py and blueprints/crests.py hand them to their pages.
  function crest(kit, size, files) {
    const own = kit[2], high = ' width="' + size + '" height="' + round(size * 1.1) + '"';
    if (!own) {
      return '<svg class="crest kit-' + kit[0] + '"' + high + ' viewBox="0 0 40 44" aria-hidden="true"><path d="' +
        files.shield + '"/><use href="' + files.icons + "#badge-" + kit[1] + '"/></svg>';
    }
    let inside, colours = "";
    if (own.picture) {
      inside = '<image href="' + own.picture + '" width="100" height="100"/>';
    } else {
      colours = classes(own.colours);
      inside = layout(own, files.crests).map(function (piece) {
        const wide = number(piece[3]);
        return '<use href="' + files.crests.pieces + "#" + piece[0] + '" x="' + number(piece[1]) + '" y="' + number(piece[2]) +
          '" width="' + wide + '" height="' + wide + '"/>';
      }).join("");
    }
    return '<svg class="crest own' + colours + '"' + high + ' viewBox="0 0 100 100" aria-hidden="true">' + inside + "</svg>";
  }

  function classes(colours) {
    return colours.map(function (colour, place) { return " c" + (place + 1) + "-" + colour; }).join("");
  }

  // [[the piece, left, top, how large], ...], from the back to the front
  function layout(recipe, facts) {
    const places = Object.assign({}, facts.places, facts.frames[recipe.frame]);
    const both = recipe.sign && recipe.letters;
    const pieces = [["frame-" + recipe.frame, 0, 0, 100]];
    if (recipe.sign) {
      const [across, down, wide, high] = places[both ? "sign_above" : "sign"];
      const large = Math.min(wide, high);
      pieces.push(["sign-" + recipe.sign, across - large / 2, down - large / 2, large]);
    }
    if (recipe.letters) {
      const [across, down, wide, high] = places[both ? "letters_below" : "letters"];
      const widths = Array.from(recipe.letters).map(function (letter) { return facts.letters[letter]; });
      const sum = widths.reduce(function (before, width) { return before + width; }, 0);
      const large = Math.min(high / facts.letter_height, wide / sum) * 100;
      let left = across - sum * large / 200;
      Array.from(recipe.letters).forEach(function (letter, place) {
        const middle = left + widths[place] * large / 200;
        pieces.push(["letter-" + letter, middle - large / 2, down - large / 2, large]);
        left += widths[place] * large / 100;
      });
    }
    return pieces;
  }

  function number(value) { return String(Math.floor(value * 10 + 0.5) / 10); }

  // Python rounds a half to the even number, 27.5 to 28 and 24.5 to 24
  function round(value) {
    const down = Math.floor(value), rest = value - down;
    return rest === 0.5 ? down + down % 2 : Math.round(value);
  }

  window.Rifty.crest = crest;
  window.Rifty.crestColours = classes;
})();
