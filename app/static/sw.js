// 元气打卡 Service Worker —— 缓存静态资源，支持离线；动态页面走网络保证数据最新
const CACHE_NAME = "yuangi-v2";
const ASSETS = ["/static/style.css", "/static/manifest.json", "/static/icon.svg"];

self.addEventListener("install", (e) => {
  e.waitUntil(caches.open(CACHE_NAME).then((c) => c.addAll(ASSETS)));
  self.skipWaiting();
});

self.addEventListener("activate", (e) => {
  e.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k !== CACHE_NAME).map((k) => caches.delete(k)))
    )
  );
  self.clients.claim();
});

self.addEventListener("fetch", (e) => {
  if (e.request.method !== "GET") return;
  // 导航请求（HTML 页面）永远走网络，避免缓存旧数据
  if (e.request.mode === "navigate") {
    e.respondWith(fetch(e.request));
    return;
  }
  // 静态资源缓存优先，离线可用
  e.respondWith(
    caches.match(e.request).then((cached) => cached || fetch(e.request))
  );
});
