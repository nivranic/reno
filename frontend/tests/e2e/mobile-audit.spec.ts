/**
 * Phone-width layout audit: no route may overflow the viewport horizontally.
 * Runs against the prepared QA fixture (see playwright.config.ts) and saves a
 * screenshot per route under the fixture root for evidence.
 */
import { expect, test } from "@playwright/test";
import { readQaManifest } from "./qa-manifest";
import path from "node:path";

const manifest = readQaManifest();
const ROUTES = [
  ["home", "/"],
  ["search", "/search?q=%E7%93%B7%E7%A0%96"],
  ["compare", "/compare"],
  ["ask", "/ask"],
  ["conflicts", "/conflicts"],
  ["reconciliation", "/reconciliation"],
  ["project", "/project"],
  ["decisions", "/decisions"],
  ["sources", "/sources"],
  ["checks", "/checks"],
  ["reports", "/reports"],
  ["collect", "/collect"],
] as const;

test.use({ viewport: { width: 412, height: 915 }, deviceScaleFactor: 2.625, isMobile: true, hasTouch: true });

for (const [name, route] of ROUTES) {
  test(`phone layout stays inside the viewport: ${name}`, async ({ page }) => {
    const errors: string[] = [];
    page.on("pageerror", (error) => errors.push(String(error)));
    await page.goto(route, { waitUntil: "networkidle" });
    await expect(page.locator("#root")).toBeVisible();
    const metrics = await page.evaluate(() => ({
      scrollWidth: document.documentElement.scrollWidth,
      clientWidth: document.documentElement.clientWidth,
      innerWidth: window.innerWidth,
      bodyScroll: document.body.scrollWidth,
      text: (document.body.innerText || "").slice(0, 400),
    }));
    await page.screenshot({ path: path.join(manifest.root, "mobile-audit", `${name}.png`), fullPage: true });
    expect(metrics.text.length).toBeGreaterThan(0);
    // An unknown route renders the app's own 404 page; never let that pass.
    expect(metrics.text, `${name} rendered the router error page`)
      .not.toMatch(/HTTP 404|Not Found|页面不存在/);
    expect(errors, "page errors").toEqual([]);
    expect(metrics.scrollWidth, `${name} document overflow (${JSON.stringify(metrics)})`)
      .toBeLessThanOrEqual(metrics.clientWidth + 1);
  });
}
