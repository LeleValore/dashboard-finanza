// Tiene in memoria solo stile e icone, così l'app si apre in fretta. Le pagine con i
// dati arrivano sempre dal server: un dato vecchio su stop e regime farebbe danni.
const CACHE = "tutor-v1";
const STATIC = ["/static/style.css", "/static/app.js", "/static/icon-192.png"];

self.addEventListener("install", function (event) {
  event.waitUntil(caches.open(CACHE).then(function (cache) { return cache.addAll(STATIC); }));
});

self.addEventListener("activate", function (event) {
  event.waitUntil(caches.keys().then(function (keys) {
    return Promise.all(keys.filter(function (k) { return k !== CACHE; }).map(function (k) { return caches.delete(k); }));
  }));
});

self.addEventListener("fetch", function (event) {
  const url = new URL(event.request.url);
  if (!url.pathname.startsWith("/static/")) return;
  event.respondWith(caches.match(event.request).then(function (hit) { return hit || fetch(event.request); }));
});
