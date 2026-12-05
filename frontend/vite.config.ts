/// <reference types="vitest/config" />
import { defineConfig } from "vite";
import type { Plugin } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";
import { createHash } from "node:crypto";
import { readFileSync, writeFileSync } from "node:fs";
import { fileURLToPath, URL } from "node:url";

// Backend API target for the dev proxy. Override with RENO_API env if the
// FastAPI server runs on another port (default: `reno serve --port 8765`).
const apiTarget = process.env.RENO_API ?? "http://127.0.0.1:8765";

/** Emit the hashed asset list so the service worker can precache lazy chunks
 * without relying on a route having been visited online first. */
function precacheManifest(): Plugin {
  let assets: string[] = [];
  return {
    name: "reno-precache-manifest",
    apply: "build",
    generateBundle(_options, bundle) {
      assets = [...new Set(Object.values(bundle)
        .map((item) => `/${item.fileName}`)
        .filter((path) => path.startsWith("/assets/")))].sort();
      this.emitFile({
        type: "asset",
        fileName: "precache-manifest.json",
        source: JSON.stringify({ assets }),
      });
    },
    closeBundle() {
      if (!assets.length) return;
      const swPath = fileURLToPath(new URL("./dist/sw.js", import.meta.url));
      const source = readFileSync(swPath, "utf8");
      const version = createHash("sha256").update(assets.join("\n")).digest("hex").slice(0, 10);
      const cache = `reno-shell-v3-${version}`;
      if (!source.includes('const CACHE = "reno-shell-v3";')) {
        throw new Error("reno-precache-manifest: unexpected service worker cache declaration");
      }
      writeFileSync(swPath, source.replace('const CACHE = "reno-shell-v3";', `const CACHE = "${cache}";`), "utf8");
    },
  };
}

export default defineConfig({
  plugins: [react(), tailwindcss(), precacheManifest()],
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": { target: apiTarget, changeOrigin: false },
    },
  },
  build: {
    outDir: "dist",
    target: "es2022",
    sourcemap: false,
  },
  test: {
    environment: "jsdom",
    globals: true,
    setupFiles: ["./src/test/setup.ts"],
    css: false,
    include: ["src/**/*.test.{ts,tsx}"],
  },
});
