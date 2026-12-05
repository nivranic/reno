import { createServer, type Server } from "node:http";
import { readFile } from "node:fs/promises";
import { extname, join, normalize, resolve, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { expect, test } from "./qa-fixtures";

const DIST = resolve(fileURLToPath(new URL("../../dist", import.meta.url)));

function contentType(path: string): string {
  switch (extname(path)) {
    case ".html": return "text/html; charset=utf-8";
    case ".js": return "text/javascript; charset=utf-8";
    case ".css": return "text/css; charset=utf-8";
    case ".json": return "application/json; charset=utf-8";
    case ".webmanifest": return "application/manifest+json";
    case ".png": return "image/png";
    case ".svg": return "image/svg+xml";
    default: return "application/octet-stream";
  }
}

async function startShellServer(): Promise<{ base: string; setVersion: (value: number) => void; close: () => Promise<void> }> {
  const swTemplate = await readFile(join(DIST, "sw.js"), "utf8");
  let version = 1;
  const server: Server = createServer(async (request, response) => {
    const path = decodeURIComponent(new URL(request.url ?? "/", "http://127.0.0.1").pathname);
    if (path === "/") {
      response.writeHead(200, { "content-type": "text/html; charset=utf-8", "cache-control": "no-store" });
      response.end(`<!doctype html><html lang="zh"><body><h1>reno shell v${version}</h1><script>navigator.serviceWorker.register("/sw.js")</script></body></html>`);
      return;
    }
    if (path === "/sw.js") {
      const source = swTemplate.replace(
        /const CACHE = "reno-shell-v3-[^"]+";/,
        `const CACHE = "reno-shell-v3-v${version}";`,
      );
      response.writeHead(200, { "content-type": "text/javascript; charset=utf-8", "cache-control": "no-cache, no-store" });
      response.end(source);
      return;
    }
    const file = normalize(join(DIST, path));
    if (!file.startsWith(DIST + sep)) {
      response.writeHead(403).end();
      return;
    }
    try {
      const body = await readFile(file);
      response.writeHead(200, { "content-type": contentType(file) });
      response.end(body);
    } catch {
      response.writeHead(404).end();
    }
  });
  await new Promise<void>((resolveReady) => server.listen(0, "127.0.0.1", resolveReady));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("shell server did not bind a TCP port");
  return {
    base: `http://127.0.0.1:${address.port}`,
    setVersion: (value: number) => { version = value; },
    close: () => new Promise((resolveClosed, reject) => server.close((error) => error ? reject(error) : resolveClosed())),
  };
}

test("a new shell version activates and removes the previous versioned cache", async ({ page }) => {
  const shell = await startShellServer();
  try {
    await page.goto(`${shell.base}/`);
    await page.evaluate(async () => {
      if (!("serviceWorker" in navigator)) throw new Error("service worker unavailable");
      await navigator.serviceWorker.ready;
      if (!navigator.serviceWorker.controller) {
        await new Promise<void>((resolveControlled) => {
          navigator.serviceWorker.addEventListener("controllerchange", () => resolveControlled(), { once: true });
        });
      }
    });
    await expect.poll(() => page.evaluate(() => caches.keys())).toContain("reno-shell-v3-v1");

    shell.setVersion(2);
    await page.reload();
    await expect.poll(() => page.evaluate(() => caches.keys())).toContain("reno-shell-v3-v2");
    await expect.poll(async () => (await page.evaluate(() => caches.keys())).includes("reno-shell-v3-v1")).toBe(false);
    const keys = await page.evaluate(() => caches.keys());
    expect(keys).not.toContain("reno-shell-v3-v1");
  } finally {
    await shell.close();
  }
});
