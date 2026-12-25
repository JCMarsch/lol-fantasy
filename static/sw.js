// Takes the place of the first version at this same address and deletes its copies. It lies in /static, so
// the browser lets it work for pages under /static only, and our pages are not there: it stores nothing in
// practice. If it is ever given the whole site, it still keeps only our fixed files (styles, scripts, fonts, icons).
// Pages are NEVER stored: they belong to the person who is signed in, and the next one on this phone
// must not see them. The first version did store pages, so its copies are deleted here.
const CACHE = "rifty-static-v2";

self.addEventListener("install", function () {
  self.skipWaiting();
});

self.addEventListener("activate", function (event) {
  event.waitUntil(caches.keys().then(function (names) {
    const old = names.filter(function (name) { return name !== CACHE; });
    return Promise.all(old.map(function (name) { return caches.delete(name); }));
  }).then(function () { return self.clients.claim(); }));
});

function isOurStaticFile(request) {
  const address = new URL(request.url);
  return request.method === "GET" && address.origin === self.location.origin && address.pathname.startsWith("/static/");
}

self.addEventListener("fetch", function (event) {
  if (!isOurStaticFile(event.request)) return;          // the browser does it as if we were not here
  event.respondWith(newestOrCopy(event.request));
});

async function newestOrCopy(request) {
  const cache = await caches.open(CACHE);
  try {
    const answer = await fetch(request);
    if (answer.ok) await cache.put(request, answer.clone());
    return answer;
  } catch (offline) {
    const copy = await cache.match(request);
    if (copy) return copy;
    throw offline;
  }
}
