/** Register the shell service worker in production over HTTPS only.
 * LAN HTTP has no secure context, so Safari/Chrome refuse the registration;
 * the app stays fully usable, only installability/offline shell are absent. */
export function registerPwa() {
  if (!import.meta.env.PROD) return;
  if (typeof window === "undefined" || !window.isSecureContext) return;
  if (!("serviceWorker" in navigator)) return;
  window.addEventListener("load", () => {
    void navigator.serviceWorker.register("/sw.js").catch(() => {
      /* registration is an enhancement; never block the app on it */
    });
  }, { once: true });
}
