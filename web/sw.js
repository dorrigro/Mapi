/* Service worker: cache da PWA + Web Push (resposta e aprovação no relógio). */

const CACHE = "infinite-v2";
const ASSETS = [
  "/",
  "/pc",
  "/watch",
  "/app.js",
  "/style.css",
  "/manifest.webmanifest",
  "/manifest-watch.webmanifest",
  "/icon.svg",
];

self.addEventListener("install", (event) => {
  event.waitUntil(caches.open(CACHE).then((cache) => cache.addAll(ASSETS)).then(() => self.skipWaiting()));
});

self.addEventListener("activate", (event) => {
  event.waitUntil(self.clients.claim());
});

self.addEventListener("fetch", (event) => {
  const request = event.request;
  if (request.method !== "GET" || request.url.includes("/api/") || request.url.includes("/ws")) {
    return;
  }
  event.respondWith(
    caches.match(request).then((cached) => cached || fetch(request).catch(() => caches.match("/")))
  );
});

self.addEventListener("push", (event) => {
  let data = { title: "Infinite", body: "", kind: "" };
  try {
    data = { ...data, ...event.data.json() };
  } catch (err) {
    data.body = event.data ? event.data.text() : "";
  }
  const approval = data.kind === "approval";
  event.waitUntil(
    self.registration.showNotification(data.title || "Infinite", {
      body: data.body || "",
      data,
      tag: approval ? `approval-${data.id || ""}` : "answer",
      renotify: true,
      actions: approval
        ? [
            { action: "ok", title: "Autorizar" },
            { action: "no", title: "Negar" },
          ]
        : [],
    })
  );
});

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  const data = event.notification.data || {};
  const action = event.action;
  event.waitUntil(
    self.clients.matchAll({ type: "window", includeUncontrolled: true }).then((clients) => {
      const target = clients[0];
      if (target) {
        target.focus();
        if (data.kind === "approval" && (action === "ok" || action === "no")) {
          target.postMessage({ type: "approval", id: data.id, decision: action === "ok" });
        }
        return;
      }
      return self.clients.openWindow("/");
    })
  );
});
