// Drives real browsers for the Python tests. browsers.py starts it, writes one order on each line, and reads one answer
// on each line. Orders for different pages run at the same time, so six browsers can really act at once.
// Playwright is not part of the website. Where it is missing, these tests are skipped.
const { chromium } = require(process.argv[2]);

const pages = {};                                       // {name: {page, context, trouble: [...], rules: [...]}}
let browser;

// How this page's requests are treated: {path: "/choose", what: ..., ms, times}. what is one of
//   "lose the question", "lose the answer", "delay" (the question), "delay the answer",
//   "arrive late" (the page has given up, and the question still reaches the server), "answer" (somebody else does)
async function route(entry, route_now) {
  const path = new URL(route_now.request().url()).pathname;
  const rule = entry.rules.find(function (one) { return path.includes(one.path) && one.times !== 0; });
  if (!rule) return route_now.continue();
  if (rule.times) rule.times -= 1;
  if (rule.what === "lose the question") return route_now.abort();
  if (rule.what === "delay") {
    await new Promise(function (done) { setTimeout(done, rule.ms); });
    return route_now.continue();
  }
  if (rule.what === "answer") return route_now.fulfill({ status: rule.status, json: rule.json });
  if (rule.what === "arrive late") {
    const question = route_now.request();
    setTimeout(function () {
      entry.context.request.fetch(question.url(),
        { method: question.method(), headers: question.headers(), data: question.postData() }).catch(function () {});
    }, rule.ms);
    return route_now.abort();
  }
  const reply = await route_now.fetch();                // the server does it
  if (rule.what === "delay the answer") {
    await new Promise(function (done) { setTimeout(done, rule.ms); });
    return route_now.fulfill({ response: reply });
  }
  return route_now.abort();                             // and the page never hears of it
}

const orders = {
  async open({ name, address, cookie, width, height, still, touch }) {
    const context = await browser.newContext({
      viewport: { width: width, height: height }, hasTouch: touch, reducedMotion: still ? "reduce" : "no-preference"
    });
    const [key, value] = cookie.split(/=(.*)/s);
    await context.addCookies([{ name: key, value: value, domain: new URL(address).hostname, path: "/" }]);
    const entry = { context: context, trouble: [], rules: [] };
    pages[name] = entry;
    await orders.another_tab({ name: name, address: address, from: name });
  },
  // Another tab of the same browser: same login, same storage.
  async another_tab({ name, address, from }) {
    const entry = pages[name] || { context: pages[from].context, trouble: [], rules: [] };
    pages[name] = entry;
    entry.page = await entry.context.newPage();
    entry.page.on("pageerror", function (error) { entry.trouble.push(String(error)); });
    entry.page.on("console", function (line) { if (line.type() === "error") entry.trouble.push(line.text()); });
    await entry.page.route("**/*", function (one) { return route(entry, one).catch(function () {}); });
    await entry.page.goto(address);
  },
  async go({ name, address }) { await pages[name].page.goto(address); },
  async reload({ name }) { await pages[name].page.reload(); },
  async close({ name }) { await pages[name].page.close(); },
  async click({ name, where }) { await pages[name].page.locator(where).filter({ visible: true }).first().click({ timeout: 5000 }); },
  async type({ name, where, text }) { await pages[name].page.fill(where, text); },
  async press({ name, key }) { await pages[name].page.keyboard.press(key); },
  async drag({ name, where, to }) {
    const mouse = pages[name].page.mouse;
    const from = await pages[name].page.locator(where).first().boundingBox();
    const goal = await pages[name].page.locator(to).first().boundingBox();
    await mouse.move(from.x + 5, from.y + from.height / 2);
    await mouse.down();
    await mouse.move(from.x + 5, goal.y + goal.height / 2, { steps: 8 });
    await mouse.up();
  },
  // The visible text of one place, or "" if it is not there.
  async text({ name, where }) {
    const box = pages[name].page.locator(where).filter({ visible: true }).first();
    return await box.count() ? (await box.innerText()).replace(/\s+/g, " ").trim() : "";
  },
  async run({ name, code }) { return pages[name].page.evaluate(code); },
  // Playwright's own waiting needs eval() on the page, which the website's content policy refuses.
  async wait({ name, code, ms }) {
    const end = Date.now() + ms;
    while (!(await pages[name].page.evaluate(code).catch(function () { return false; }))) {      // it may be reloading
      if (Date.now() > end) throw new Error("not true after " + ms + " ms");
      await new Promise(function (done) { setTimeout(done, 50); });
    }
  },
  async network({ name, rules }) { pages[name].rules = rules; },
  async offline({ name, on }) { await pages[name].context.setOffline(on); },
  async trouble({ name }) { return pages[name].trouble; },
  async picture({ name, path }) { await pages[name].page.screenshot({ path: path }); },
  async close_all() {
    for (const name of Object.keys(pages)) {
      await pages[name].context.close().catch(function () {});
      delete pages[name];
    }
  }
};

async function answer(line) {
  const order = JSON.parse(line);
  let result;
  try {
    result = { id: order.id, value: await orders[order.what](order) };
  } catch (error) {
    result = { id: order.id, error: String(error) };
  }
  process.stdout.write(JSON.stringify(result) + "\n");
}

chromium.launch().then(function (started) {
  browser = started;
  process.stdout.write(JSON.stringify({ id: 0, value: "ready" }) + "\n");
  require("readline").createInterface({ input: process.stdin }).on("line", answer)
    .on("close", function () { browser.close().finally(function () { process.exit(); }); });
});
