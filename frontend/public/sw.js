/* reno shell service worker: installable PWA shell only.
 *
 * - precaches the SPA document, manifest, icons and all build assets
 * - navigation is network-first so a deploy is picked up on the next load;
 *   the cached shell is used only when the network is unavailable
 * - hashed /assets/* are cache-first (their names change on every build)
 * - /api/* is never cached: personal data must not outlive its token
 *
 * Bump CACHE when the precache list changes. Old caches are removed on
 * activate; runtime asset entries of the same version are kept.
 */
const CACHE = "reno-shell-v3";
const PRECACHE = [
  "/",
  "/manifest.webmanifest",
  "/favicon.svg",
  "/icons/icon-192.png",
  "/icons/icon-512.png",
  "/icons/icon-maskable-512.png",
  "/icons/apple-touch-icon.png",
];

// The build emits this list so lazy route chunks are available on a first
// offline deep link. If it is missing, fall back to the entry assets named by
// the cached shell.
async function manifestAssetPaths() {
  try {
    const response = await fetch("/precache-manifest.json", { cache: "no-store" });
    if (!response.ok) return [];
    const manifest = await response.json();
    return Array.isArray(manifest.assets)
      ? manifest.assets.filter((path) => typeof path === "string" && path.startsWith("/assets/"))
      : [];
  } catch {
    return [];
  }
}

function shellAssetPaths(html) {
  const paths = new Set();
  for (const match of html.matchAll(/(?:src|href)="(\/assets\/[^"]+)"/g)) {
    paths.add(match[1]);
  }
  return [...paths];
}

self.addEventListener("install", (event) => {
  event.waitUntil((async () => {
    const cache = await caches.open(CACHE);
    await cache.addAll(PRECACHE);
    let assets = await manifestAssetPaths();
    if (!assets.length) {
      const shell = await cache.match("/");
      if (shell) assets = shellAssetPaths(await shell.text());
    }
    if (assets.length) await cache.addAll(assets);
    await self.skipWaiting();
  })());
});

self.addEventListener("activate", (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key))))
      .then(() => self.clients.claim()),
  );
});

async function networkFirstShell(request) {
  const cache = await caches.open(CACHE);
  try {
    const response = await fetch(request);
    if (response.ok) await cache.put("/", response.clone());
    return response;
  } catch {
    const cached = await cache.match("/");
    if (cached) return cached;
    throw new Error("offline and no cached shell");
  }
}

async function cacheFirst(request) {
  const cache = await caches.open(CACHE);
  const hit = await cache.match(request);
  if (hit) return hit;
  const response = await fetch(request);
  if (response.ok) await cache.put(request, response.clone());
  return response;
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith("/api/")) return;

  if (request.mode === "navigate") {
    event.respondWith(networkFirstShell(request));
    return;
  }
  if (url.pathname.startsWith("/assets/") || PRECACHE.includes(url.pathname)) {
    event.respondWith(cacheFirst(request));
  }
});
