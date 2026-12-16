/* Service worker: интерфейс открывается даже без связи (а статус покажет «ПК офлайн"). */
const CACHE = "altron-v23";
const FILES = ["./", "index.html", "style.css", "app.js", "orb.js", "avatars.js", "manifest.webmanifest",
  "icons/icon-192.png", "icons/icon-512.png", "fonts/orbitron.woff2", "fonts/exo2-cyr.woff2", "fonts/exo2-lat.woff2"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.addAll(FILES)).then(() => self.skipWaiting()));
});
self.addEventListener("activate", (e) => {
  e.waitUntil(caches.keys().then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
    .then(() => self.clients.claim()));
});
self.addEventListener("fetch", (e) => {
  const u = new URL(e.request.url);
  // запросы к ПК (API) никогда не кэшируем
  if (e.request.method !== "GET" || u.origin !== location.origin || !FILES.some((f) => u.pathname.endsWith(f.replace("./", "")) || u.pathname.endsWith("/"))) return;
  // сначала сеть (свежая версия), при отсутствии сети — кэш
  e.respondWith(fetch(e.request).then((r) => {
    const copy = r.clone(); caches.open(CACHE).then((c) => c.put(e.request, copy)); return r;
  }).catch(() => caches.match(e.request)));
});
