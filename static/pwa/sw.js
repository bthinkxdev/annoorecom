/* Annoor service worker — caches core pages/assets for fast repeat visits.
 * Offline ordering and push notifications are intentionally NOT supported (PRD §4.8). */
const VERSION = "annoor-v1";
const STATIC_CACHE = VERSION + "-static";
const PAGE_CACHE = VERSION + "-pages";
const OFFLINE_URL = "/offline/";
const PRECACHE = [OFFLINE_URL, "/static/css/main.css", "/static/js/main.js"];

// Never cached: anything personal, transactional or back-office.
const BYPASS = [/^\/checkout\//, /^\/cart\//, /^\/accounts\//, /^\/vendor\//, /^\/dashboard\//, /^\/admin\//,
                /^\/payments\//, /^\/orders\//, /^\/health\//, /^\/sw\.js/];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(STATIC_CACHE).then((c) => c.addAll(PRECACHE)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((k) => !k.startsWith(VERSION)).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});

self.addEventListener("fetch", (event) => {
  const req = event.request;
  if (req.method !== "GET") return;
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (BYPASS.some((re) => re.test(url.pathname))) return;

  // Static assets & uploaded images: cache-first
  if (url.pathname.startsWith("/static/") || url.pathname.startsWith("/media/")) {
    event.respondWith(
      caches.match(req).then((hit) => hit || fetch(req).then((res) => {
        if (res.ok) { const copy = res.clone(); caches.open(STATIC_CACHE).then((c) => c.put(req, copy)); }
        return res;
      }))
    );
    return;
  }

  // Pages: network-first, fall back to the last copy, then to the offline page
  if (req.mode === "navigate" || (req.headers.get("accept") || "").includes("text/html")) {
    event.respondWith(
      fetch(req).then((res) => {
        if (res.ok && !res.headers.get("Set-Cookie")) {
          const copy = res.clone();
          caches.open(PAGE_CACHE).then((c) => c.put(req, copy));
        }
        return res;
      }).catch(() => caches.match(req).then((hit) => hit || caches.match(OFFLINE_URL)))
    );
  }
});
