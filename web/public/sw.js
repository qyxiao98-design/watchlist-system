const CACHE = 'watchlist-shell-v5a'
const SHELL = ['/', '/manifest.webmanifest', '/app-icon.svg']
self.addEventListener('install', (event) => event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(SHELL))))
self.addEventListener('activate', (event) => event.waitUntil(self.clients.claim()))
self.addEventListener('fetch', (event) => {
  if (event.request.url.includes('/api/')) return
  event.respondWith(fetch(event.request).catch(() => caches.match(event.request)))
})
