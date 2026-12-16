const cacheName='cipher-speech-shell-1'
const paths=['./','./index.html','./ort.wasm.min.js','./ort-wasm-simd-threaded.mjs','./ort-wasm-simd-threaded.wasm']
self.addEventListener('install',e=>e.waitUntil(caches.open(cacheName).then(cache=>cache.addAll(paths))))
self.addEventListener('activate',e=>e.waitUntil(self.clients.claim()))
self.addEventListener('fetch',e=>{
 const url=new URL(e.request.url)
 url.search=''
 if(paths.some(path=>new URL(path,self.location.href).href===url.href))
  e.respondWith(caches.open(cacheName).then(async cache=>(await cache.match(url.href))||fetch(e.request)))
})