self.addEventListener("install", function () { self.skipWaiting(); });
self.addEventListener("activate", function (e) { e.waitUntil(self.clients.claim()); });

self.addEventListener("fetch", function (e) {
  if (e.request.mode === "navigate") {
    e.respondWith(
      fetch(e.request).catch(function () {
        return new Response(
          "<!doctype html><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>" +
          "<body style='font-family:sans-serif;text-align:center;padding:3rem'>" +
          "<h2>Hors connexion</h2><p>Connectez-vous au Wi-Fi de l'entreprise puis rechargez la page.</p>",
          { headers: { "Content-Type": "text/html; charset=utf-8" } }
        );
      })
    );
  }
});