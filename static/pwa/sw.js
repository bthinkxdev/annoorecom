/* Annoor service worker — caches core pages/assets for fast repeat visits.
 * Offline ordering and push notifications are intentionally NOT supported (PRD §4.8). */
const VERSION = "annoor-v4";   // bump to purge every older cache on the next visit
const STATIC_CACHE = VERSION + "-static";
const OFFLINE_URL = "/offline/";
const PRECACHE = [OFFLINE_URL];   // only things that always exist; a missing file would make the whole install fail

// Never handled by the worker at all: anything personal, transactional or back-office.
// HTML is never cached either (see the navigation rule below), so this list is defence in depth.
const BYPASS = [/^\/checkout\//, /^\/cart\//, /^\/accounts\//, /^\/vendor\//, /^\/dashboard\//, /^\/admin\//,
                /^\/payments\//, /^\/orders\//, /^\/notifications\//, /^\/reports\//, /^\/marketing\//,
                /^\/health\//, /^\/sw\.js/];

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

  // Stylesheets and scripts: network-first, so a deploy is never masked by a stale cached copy
  if (/^\/static\/(css|js)\//.test(url.pathname)) {
    event.respondWith(
      fetch(req).then((res) => {
        if (res.ok) { const copy = res.clone(); caches.open(STATIC_CACHE).then((c) => c.put(req, copy)); }
        return res;
      }).catch(() => caches.match(req))
    );
    return;
  }

  // Images, fonts and uploads: cache-first
  if (url.pathname.startsWith("/static/") || url.pathname.startsWith("/media/")) {
    event.respondWith(
      caches.match(req).then((hit) => hit || fetch(req).then((res) => {
        if (res.ok) { const copy = res.clone(); caches.open(STATIC_CACHE).then((c) => c.put(req, copy)); }
        return res;
      }))
    );
    return;
  }

  // Pages: NETWORK ONLY. Every page carries per-visitor state (cart and wishlist badges, signed-in name, CSRF
  // token), and a worker cannot see Set-Cookie, so no HTML is ever stored. Offline we show the offline page.
  if (req.mode === "navigate" || (req.headers.get("accept") || "").includes("text/html")) {
    event.respondWith(fetch(req).catch(() => caches.match(OFFLINE_URL)));
  }
});
