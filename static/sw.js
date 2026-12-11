// Solo guarda archivos estáticos: nunca páginas con datos personales.
const CACHE = 'zonacero-2';
const SIN_CONEXION = '/static/sin-conexion.html';

self.addEventListener('install', e => {
  e.waitUntil(caches.open(CACHE).then(c => c.addAll([SIN_CONEXION, '/static/style.css', '/static/logo.png', '/static/cola.js', '/static/vista.js'])));
  self.skipWaiting();
});

self.addEventListener('activate', e => {
  e.waitUntil(caches.keys()
    .then(claves => Promise.all(claves.filter(c => c !== CACHE).map(c => caches.delete(c))))
    .then(() => self.clients.claim()));
});

self.addEventListener('fetch', e => {
  const url = new URL(e.request.url);
  if (e.request.method !== 'GET' || url.origin !== location.origin) return;
  if (e.request.mode === 'navigate') {
    e.respondWith(fetch(e.request).catch(() => caches.match(SIN_CONEXION)));
  } else if (url.pathname.startsWith('/static/')) {
    // Primero la red, para no mostrar versiones viejas; la copia es solo para cuando no hay señal.
    e.respondWith(fetch(e.request).then(r => {
      if (r.ok) { const copia = r.clone(); caches.open(CACHE).then(c => c.put(e.request, copia)); }
      return r;
    }).catch(() => caches.match(e.request).then(r => r || Response.error())));
  }
});

self.addEventListener('push', e => {
  let d = {};
  try { d = e.data.json(); } catch { /* aviso sin datos */ }
  e.waitUntil(self.registration.showNotification('ZonaCero', {
    body: d.texto || 'Tienes un aviso nuevo.',
    icon: '/static/icono-192.png',
    tag: d.id ? 'aviso-' + d.id : undefined,
    data: { url: d.url },
  }));
});

self.addEventListener('notificationclick', e => {
  e.notification.close();
  let url = new URL(e.notification.data.url || '/avisos', location.origin);
  if (url.origin !== location.origin) url = new URL('/avisos', location.origin);
  e.waitUntil(self.clients.matchAll({ type: 'window' }).then(async ventanas => {
    for (const v of ventanas) {
      try { await v.focus(); if (await v.navigate(url.href)) return; } catch { /* se abre otra */ }
    }
    return self.clients.openWindow(url.href);
  }));
});
