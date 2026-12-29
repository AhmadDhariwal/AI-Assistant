/* Offline app-shell service worker for Studio phone.
 * Stores ONLY this page's own static shell files. Never stores API replies, chat text, or pairing codes.
 */
'use strict';

const VERSION = '__STUDIO_SHELL_VERSION__';
const FILES = /*__STUDIO_SHELL_FILES__*/[];
const CACHE = `studio-phone-shell-${VERSION}`;
const ALLOWED = new Set(FILES);
/* When remote access is off, Windows drops the packets. Without a limit, the saved page would wait. */
const WAIT_MS = 5000;
/* The build puts a hash of the content into these names. The manifest and the icons keep their names. */
const HASHED = /\.(?:js|css)$/;
/* The pages that were opened from the saved shell. */
const savedPages = new Set();

self.addEventListener('install', (event) => {
  event.waitUntil((async () => {
    if (!FILES.length) return;
    const cache = await caches.open(CACHE);
    for (const path of FILES) {
      const response = await fetch(path, { cache: 'no-store', credentials: 'omit' });
      if (!response.ok) throw new Error('shell-fetch-failed');
      await cache.put(path, response);
    }
    await self.skipWaiting();
  })());
});

self.addEventListener('activate', (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)));
    await self.clients.claim();
  })());
});

self.addEventListener('fetch', (event) => {
  const { request } = event;
  if (request.method !== 'GET') return;
  const url = new URL(request.url);
  if (url.origin !== self.location.origin || url.search !== '') return;
  if (url.pathname.startsWith('/v1/') || !ALLOWED.has(url.pathname)) return;

  if (url.pathname === '/') {
    event.respondWith((async () => {
      try {
        const late = new Promise((resolve) => setTimeout(resolve, WAIT_MS));
        const response = await Promise.race([fetch(request), late]);
        if (response && response.ok) return response;
      } catch {
        // Laptop unreachable or offline.
      }
      savedPages.add(event.resultingClientId);
      const cache = await caches.open(CACHE);
      return (await cache.match('/')) || new Response('Laptop offline', {
        status: 503,
        headers: { 'Content-Type': 'text/plain; charset=utf-8' },
      });
    })());
    return;
  }

  /* A page gets its manifest and icons from where it came from itself: the laptop or the saved shell.
     Otherwise it would mix two versions while an update is on its way. */
  if (!HASHED.test(url.pathname) && !savedPages.has(event.clientId)) return;

  event.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const cached = await cache.match(url.pathname);
    return cached || fetch(request);
  })());
});
