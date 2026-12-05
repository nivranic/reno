import { defineConfig } from "@playwright/test";
import base from "./playwright.config";

/**
 * One-off WebKit engine run for mobile layout/IME checks. The default config
 * stays Chromium-only so `npm run test:e2e` does not require a WebKit download.
 * Usage:
 *   npx playwright install webkit
 *   npx playwright test -c playwright.webkit.config.ts tests/e2e/mobile-audit.spec.ts
 */
export default defineConfig({
  ...base,
  projects: [{ name: "webkit", use: { browserName: "webkit" } }],
});
