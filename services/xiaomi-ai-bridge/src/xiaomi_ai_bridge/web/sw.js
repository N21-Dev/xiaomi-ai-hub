/* AI 中枢的 service worker。
 *
 * 只做三件事：静态壳缓存、离线兜底、推送接收。
 *
 * 明确不碰的东西：
 *   - /api/*       设备状态、对话、SSE 事件流一律直连。缓存会让人看到过期数据，
 *                  更糟的是把「灯关了」缓存成「灯开着」。
 *   - 非 GET 请求  写操作不能被重放。
 *   - 导航页面     不做缓存，离线时给一张明确的说明页，而不是一个半死的界面。
 */

const CACHE = "hub-shell-v1";

// 这些路径内容稳定（或带内容哈希），可以放心走缓存
const STATIC_PATHS = new Set([
  "/app.css",
  "/app.js",
  "/manifest.json",
  "/speaker.png",
]);

const OFFLINE_HTML = `<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>连不上中枢</title>
<style>
  :root { color-scheme: light dark; }
  body {
    margin: 0; min-height: 100vh; display: grid; place-items: center;
    font: 15px/1.6 -apple-system, "PingFang SC", system-ui, sans-serif;
    background: #f5f6f2; color: #1b1e23;
    padding: env(safe-area-inset-top) 24px env(safe-area-inset-bottom);
  }
  @media (prefers-color-scheme: dark) {
    body { background: #0e1013; color: #f1f3f5; }
    .hint { color: #a6adb7 !important; }
  }
  .box { max-width: 320px; text-align: center; }
  h1 { font-size: 17px; font-weight: 600; margin: 0 0 8px; }
  .hint { font-size: 13px; color: #5a6472; margin: 0 0 20px; }
  a {
    display: inline-block; padding: 11px 22px; border-radius: 999px;
    background: #00795c; color: #fff; text-decoration: none;
    font-size: 14px; font-weight: 600;
  }
</style>
</head>
<body>
  <div class="box">
    <h1>连不上中枢</h1>
    <p class="hint">检查家里的中枢是否在线，或换个网络再试。设备状态需要实时数据，离线时不做展示。</p>
    <a href="/">重试</a>
  </div>
</body>
</html>`;

self.addEventListener("install", () => {
  // 新版本立刻接手，避免用户装完还停在旧壳上
  self.skipWaiting();
});

self.addEventListener("activate", (event) => {
  event.waitUntil((async () => {
    const keys = await caches.keys();
    await Promise.all(keys.filter((key) => key !== CACHE).map((key) => caches.delete(key)));
    await self.clients.claim();
  })());
});

/** 先给缓存、后台再拉一次。下次打开就是新的。 */
async function staleWhileRevalidate(request) {
  const cache = await caches.open(CACHE);
  const cached = await cache.match(request);
  const network = fetch(request)
    .then((response) => {
      if (response && response.ok) cache.put(request, response.clone());
      return response;
    })
    .catch(() => null);
  return cached || (await network) || Response.error();
}

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET") return;

  const url = new URL(request.url);
  if (url.origin !== self.location.origin) return;
  // 接口与事件流一律直连，绝不代答
  if (url.pathname.startsWith("/api/")) return;

  if (request.mode === "navigate") {
    event.respondWith((async () => {
      try {
        return await fetch(request);
      } catch (error) {
        return new Response(OFFLINE_HTML, {
          status: 200,
          headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" },
        });
      }
    })());
    return;
  }

  const cacheable = STATIC_PATHS.has(url.pathname) || url.pathname.startsWith("/icon-");
  if (!cacheable) return;
  event.respondWith(staleWhileRevalidate(request));
});

self.addEventListener("push", (event) => {
  let payload = {};
  try {
    payload = event.data ? event.data.json() : {};
  } catch (error) {
    payload = { body: event.data ? event.data.text() : "" };
  }

  const title = payload.title || "AI 中枢";
  event.waitUntil(self.registration.showNotification(title, {
    body: payload.body || "",
    icon: "/icon-192.png",
    badge: "/icon-192.png",
    // 同一个 tag 会覆盖旧通知，避免攒一堆「设备离线」
    tag: payload.tag || "hub",
    data: { url: payload.url || "/" },
  }));
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const target = new URL(
    (event.notification.data && event.notification.data.url) || "/",
    self.location.origin,
  ).href;

  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
    for (const client of windows) {
      if (client.url.startsWith(self.location.origin)) {
        await client.focus();
        if ("navigate" in client) await client.navigate(target);
        return;
      }
    }
    await self.clients.openWindow(target);
  })());
});
