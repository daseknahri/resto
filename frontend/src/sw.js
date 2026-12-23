/* global clients */
import { precacheAndRoute, cleanupOutdatedCaches, createHandlerBoundToURL } from 'workbox-precaching';
import { NavigationRoute, registerRoute } from 'workbox-routing';
import { NAVIGATION_DENYLIST } from './lib/swNavigationDenylist.js';

// Workbox injects the precache manifest here at build time.
// Includes all Vite-generated JS/CSS chunks, index.html, and icons.
precacheAndRoute(self.__WB_MANIFEST);
cleanupOutdatedCaches();

// Wave D-C: runtime CacheFirst for hashed build assets that are NOT
// precached (owner/admin/customer pages, Sentry, Leaflet, locales).
// Hashed filenames are immutable, so cache-first is safe; a new deploy
// uses new hashes and cleanupOutdatedCaches drops the old precache.
const RUNTIME_CACHE = 'kepoli-assets-v1';
self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  if (!url.pathname.startsWith('/assets/')) return;
  event.respondWith(
    caches.open(RUNTIME_CACHE).then(async (cache) => {
      const hit = await cache.match(request);
      if (hit) return hit;
      const res = await fetch(request);
      if (res && res.ok) cache.put(request, res.clone());
      return res;
    }),
  );
});

// SPA shell: serve cached index.html for SPA navigation requests so the
// app opens instantly on repeat visits even when the network is slow.
// API fetch() calls are not "navigation" requests — they bypass this.
// Heavy28-A: denylist backend/file navigations (/api/, /media/ PDFs,
// Django /admin/, robots/sitemap, assets) so a full-page navigation to
// them reaches the server instead of receiving the SPA shell.
registerRoute(
  new NavigationRoute(createHandlerBoundToURL('/index.html'), {
    denylist: NAVIGATION_DENYLIST,
  }),
);

// ── Push event ───────────────────────────────────────────────────────────────
self.addEventListener('push', (event) => {
  if (!event.data) return;

  // Default URL is the neutral app root, not an owner-only page: the same
  // /sw.js serves owner, customer, and driver, so a url-less push must never
  // mis-route a customer/driver to /owner/orders.
  let payload = { title: 'New notification', body: '', url: '/' };
  try {
    payload = { ...payload, ...event.data.json() };
  } catch {
    payload.body = event.data.text();
  }

  const targetUrl = payload.url || '/';

  const options = {
    body: payload.body,
    icon: '/icon-192.png',
    badge: '/icon-192.png',
    // Wave D-A: driver offers opt in via payload.require_interaction — the
    // notification stays until the driver acts (60s offer window, phone in
    // pocket) and vibrates like a call. Everything else keeps auto-dismiss.
    requireInteraction: payload.require_interaction === true,
    data: {
      url: targetUrl,
      job_id: payload.job_id ?? null,
      order_number: payload.order_number ?? null,
      offer_expires_at: payload.offer_expires_at ?? null,
    },
  };
  if (payload.require_interaction === true) {
    options.vibrate = [200, 100, 200, 100, 400];
  }

  // Notifications that share a `tag` REPLACE each other, so a static tag made
  // every distinct push overwrite the previous one — during a rush the owner
  // saw only the latest order. Group ONLY when the backend explicitly opts in
  // via `payload.tag`; otherwise OMIT the tag so each push stacks. We do not
  // derive a tag from `payload.url`, because the backend sends the same url
  // for genuinely distinct events (e.g. every new order → /owner/orders), so a
  // url-derived tag would recreate the exact collapse this fixes. `renotify`
  // is only valid alongside a `tag`.
  if (typeof payload.tag === 'string' && payload.tag) {
    options.tag = payload.tag;
    options.renotify = true;
  }

  event.waitUntil(self.registration.showNotification(payload.title, options));
});

// ── Notification click ────────────────────────────────────────────────────────
self.addEventListener('notificationclick', (event) => {
  event.notification.close();
  const targetUrl = event.notification.data?.url || '/';

  event.waitUntil(
    clients
      .matchAll({ type: 'window', includeUncontrolled: true })
      .then((clientList) => {
        for (const client of clientList) {
          if ('focus' in client) {
            return Promise.resolve(client.navigate(targetUrl)).then((c) => (c || client).focus());
          }
        }
        if (clients.openWindow) return clients.openWindow(targetUrl);
      }),
  );
});
