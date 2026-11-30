import { defineConfig, devices } from "@playwright/test";
import base from "./playwright.config";

/** Same fixture and specs, but a Pixel-7-sized touch viewport. */
export default defineConfig({
  ...base,
  projects: [{ name: "phone", use: { ...devices["Pixel 7"] } }],
});
