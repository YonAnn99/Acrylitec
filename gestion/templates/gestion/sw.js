// Service worker de Acrylitec (se sirve desde /sw.js para controlar todo el sitio).
// Las páginas siempre van a la red: no se guardan ventas ni clientes en el equipo.
// Solo se guardan archivos estáticos y la página "sin conexión".
// Al cambiar VERSION se borra el caché anterior.
const VERSION = 'acrylitec-v5';
const OFFLINE_URL = '/offline/';
const PRECARGA = [OFFLINE_URL, {% for url in iconos %}'{{ url }}', {% endfor %}];
const CDNS = ['https://cdn.jsdelivr.net', 'https://fonts.googleapis.com', 'https://fonts.gstatic.com', 'https://code.jquery.com'];

self.addEventListener('install', (event) => {
    event.waitUntil(caches.open(VERSION).then((cache) => cache.addAll(PRECARGA)));
    self.skipWaiting();
});

self.addEventListener('activate', (event) => {
    event.waitUntil(
        caches.keys()
            .then((nombres) => Promise.all(nombres.filter((n) => n !== VERSION).map((n) => caches.delete(n))))
            .then(() => self.clients.claim())
    );
});

self.addEventListener('fetch', (event) => {
    const req = event.request;
    if (req.method !== 'GET') return;  // POST y AJAX de guardado: directo a la red
    const url = new URL(req.url);

    // Páginas: red siempre; sin conexión, la página "sin conexión"
    if (req.mode === 'navigate') {
        event.respondWith(fetch(req).catch(() => caches.match(OFFLINE_URL)));
        return;
    }

    const guardar = (resp) => {
        if (resp.ok || resp.type === 'opaque') {
            const copia = resp.clone();
            caches.open(VERSION).then((cache) => cache.put(req, copia));
        }
        return resp;
    };

    // CDNs (la versión va en la URL): primero el caché, para abrir rápido
    if (CDNS.includes(url.origin)) {
        event.respondWith(caches.match(req).then((guardado) => guardado || fetch(req).then(guardar)));
        return;
    }

    // Estáticos propios (main.css, motion.js…): sus nombres no cambian entre
    // versiones, así que primero la red para que cada deploy llegue; el caché
    // solo sirve si no hay conexión.
    if (url.origin === self.location.origin && url.pathname.startsWith('/static/')) {
        // cache: 'no-cache' = preguntar al servidor si cambió (304 si no), sin Ctrl+F5
        event.respondWith(fetch(req, { cache: 'no-cache' }).then(guardar).catch(() => caches.match(req)));
        return;
    }
    // Todo lo demás (/media/, AJAX GET): sin tocar
});
