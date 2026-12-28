self.addEventListener('fetch',e=>{e.respondWith(fetch(e.request).catch(()=>caches.match(e.request)))});
self.addEventListener('install',e=>e.waitUntil(caches.open('t4').then(c=>c.addAll(['./','index.html','manifest.webmanifest','icon.svg']))));
