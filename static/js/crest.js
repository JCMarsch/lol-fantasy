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
      inside = own.letters ? letters(own, files.crests) : sign(own, size, files.crests);
    }
    return '<svg class="crest own' + colours + '"' + high + ' viewBox="0 0 100 100" aria-hidden="true">' + inside + "</svg>";
  }

  function classes(colours) {
    return colours.map(function (colour, place) { return " c" + (place + 1) + "-" + colour; }).join("");
  }

  function use(facts, name, x, y, large) {
    return '<use href="' + facts.pieces + "#" + name + '" x="' + number(x) + '" y="' + number(y) + '" width="' + number(large) +
      '" height="' + number(large) + '"/>';
  }

  function sign(recipe, size, facts) {
    const frame = size >= facts.small ? recipe.frame : "none";
    const [x, y, large] = frame === "orbit" ? facts.signs[recipe.sign].orbit : facts.frames[frame];
    return (frame === "none" ? "" : use(facts, "frame-" + frame, 0, 0, 100)) + use(facts, "sign-" + recipe.sign, x, y, large);
  }

  const LETTER_HIGH = 0.74;                               // a letter in its box. crests.py says what all this is for

  function letters(recipe, facts) {
    const way = facts.ways[recipe.frame], word = recipe.letters === "I" ? ["I-alone"] : recipe.letters.split("");
    let cut = "letter", row = spaced(word, facts.sizes.letter, 8.5);
    if (row.wide > 190) {
      cut = "slim";
      row = spaced(word, facts.sizes.slim, 7.5);
    }
    const mostHigh = word.length === 1 ? way.high_alone : way.high;
    const scale = Math.min(way.wide / ((row.wide + 100 * way.lean + 17) * LETTER_HIGH), mostHigh / (117 * LETTER_HIGH));
    const left = way.across - (row.wide * LETTER_HIGH / 2 - way.lean * 37) * scale, top = way.down - 39 * scale;
    const place = "matrix(" + [number(scale, 4), 0, number(-way.lean * scale, 4), number(scale, 4), number(left, 2), number(top, 2)].join(" ") + ")";

    function layer(end) {
      return '<g transform="' + place + '">' + row.spots.map(function (spot) {
        return use(facts, cut + "-" + spot[0] + end, (spot[1] + facts.sizes[cut][spot[0]].wide / 2) * LETTER_HIGH - 50, -8, 100);
      }).join("") + "</g>";
    }

    let drawn = recipe.frame === "none" ? "" : use(facts, "frame-" + recipe.frame, 0, 0, 100);
    if (!way.fold) return drawn + (way.block ? layer("-block") : "") + layer("-edge") + layer("");
    ["-edge", ""].forEach(function (end) {
      [[0, 50.6, way.fold, 0], [50, 50, -way.fold, 100 * way.fold]].forEach(function ([x, room, slope, down]) {
        drawn += '<svg x="' + x + '" y="0" width="' + number(room) + '" height="100" viewBox="' + x + " 0 " + number(room) +
          ' 100"><g transform="matrix(1 ' + number(slope, 4) + " 0 1 0 " + number(down) + ')">' + layer(end) + "</g></svg>";
      });
    });
    return drawn;
  }

  function spaced(word, sizes, gap) {
    let x = 0;
    const spots = word.map(function (letter, place) {
      if (place) {
        const before = sizes[word[place - 1]];
        const free = Math.min.apply(null, before.right.map(function (right, row) { return right + sizes[letter].left[row]; }));
        x += before.wide + gap - Math.min(free, 26);
      }
      return [letter, x];
    });
    return { spots: spots, wide: x + sizes[word[word.length - 1]].wide };
  }

  function number(value, places) {
    const whole = Math.pow(10, places || 1);
    return String(Math.floor(value * whole + 0.5) / whole);
  }

  // Python rounds a half to the even number, 27.5 to 28 and 24.5 to 24
  function round(value) {
    const down = Math.floor(value), rest = value - down;
    return rest === 0.5 ? down + down % 2 : Math.round(value);
  }

  window.Rifty.crest = crest;
  window.Rifty.crestColours = classes;
})();
