// TOUCHDOWN T4 service worker v17
// HTML/index + JSON: network-first (fresh deploy shows immediately, cache is
// offline fallback only). Static assets: stale-while-revalidate.
const C = 'touchdown-t4-v17';
const STATIC = ['manifest.webmanifest', 'icon.svg', 'logo.webp', 'apex-logo.webp', 'cover.webp'];

self.addEventListener('install', e => {
  e.waitUntil((async () => {
    const c = await caches.open(C);
    // cache:'reload' bypasses the HTTP cache so precache is never stale.
    await Promise.allSettled(
      ['./', 'index.html', ...STATIC].map(u =>
        c.add(new Request(new URL(u, self.location.href), { cache: 'reload' }))));
    await self.skipWaiting(); // activate immediately, don't wait for tabs to close
  })());
});

self.addEventListener('activate', e => {
  e.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter(k => k !== C).map(k => caches.delete(k)));
    await self.clients.claim(); // control open pages right away
  })());
});

self.addEventListener('message', e => {
  if (e.data === 'SKIP_WAITING') self.skipWaiting();
});

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;
  const u = new URL(req.url);
  if (u.origin !== location.origin) return; // Worker API / map tiles: straight to network

  const isPage = req.mode === 'navigate' ||
    u.pathname.endsWith('/') || u.pathname.endsWith('.html');
  const isJson = u.pathname.endsWith('.json');

  if (isPage || isJson) {
    // Network-first: always try fresh; fall back to cache only when offline.
    e.respondWith((async () => {
      try {
        const r = await Promise.race([
          fetch(req, { cache: 'no-store' }),
          new Promise((_, rej) => setTimeout(() => rej(new Error('slow network')), 4000))]);
        if (r.ok) {
          const c = await caches.open(C);
          // Cache under the plain path (query strings like ?t= must not split
          // entries, and positions.json must not overwrite data.json).
          await c.put(isPage ? 'index.html' : u.pathname.split('/').pop(), r.clone());
        }
        return r;
      } catch (err) {
        const hit = await caches.match(isPage ? 'index.html' : u.pathname.split('/').pop());
        if (hit) return hit;
        throw err;
      }
    })());
    return;
  }

  // Static assets: serve cache instantly, refresh in background.
  e.respondWith((async () => {
    const c = await caches.open(C);
    const hit = await c.match(req);
    const net = fetch(req).then(r => {
      if (r.ok) c.put(req, r.clone());
      return r;
    }).catch(() => hit);
    return hit || net;
  })());
});
