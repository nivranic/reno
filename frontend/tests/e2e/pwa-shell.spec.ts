import { expect, test } from "./qa-fixtures";

test("production shell registers a root-scoped service worker and serves the cached shell offline", async ({ page, context }) => {
  await page.goto("/");
  await expect(page.getByRole("link", { name: "我的装修" })).toBeVisible();
  const icon = await page.request.get("/icons/icon-192.png");
  expect(icon.status()).toBe(200);
  expect(icon.headers()["content-type"]).toContain("image/png");

  const registration = await page.evaluate(async () => {
    if (!("serviceWorker" in navigator)) throw new Error("service worker unavailable");
    const ready = await navigator.serviceWorker.ready;
    if (!navigator.serviceWorker.controller) {
      await new Promise<void>((resolve) => {
        navigator.serviceWorker.addEventListener("controllerchange", () => resolve(), { once: true });
      });
    }
    return { scope: ready.scope, controlled: !!navigator.serviceWorker.controller };
  });
  expect(registration.controlled).toBe(true);
  expect(new URL(registration.scope).pathname).toBe("/");

  await expect.poll(() => page.evaluate(async () => {
    const cacheName = (await caches.keys()).find((name) => name.startsWith("reno-shell-v3-"));
    if (!cacheName) return false;
    const cache = await caches.open(cacheName);
    return (await cache.match("/")) !== undefined;
  })).toBe(true);

  await context.setOffline(true);
  try {
    const response = await page.goto("/checks");
    expect(response?.status()).toBe(200);
    await expect(page.getByRole("link", { name: "我的装修" })).toBeVisible();
    await expect(page.getByText(/Failed to fetch dynamically imported module/)).toHaveCount(0);
  } finally {
    await context.setOffline(false);
  }
});
