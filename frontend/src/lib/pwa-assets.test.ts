import { existsSync, readFileSync, statSync } from "node:fs";
import { dirname, join } from "node:path";
import { describe, expect, it } from "vitest";

function frontendRoot() {
  let dir = process.cwd();
  for (let i = 0; i < 4; i += 1) {
    if (existsSync(join(dir, "public", "manifest.webmanifest"))) return dir;
    dir = dirname(dir);
  }
  throw new Error(`cannot locate frontend root from ${process.cwd()}`);
}

const publicFile = (name: string) => join(frontendRoot(), "public", name);
const read = (name: string) => readFileSync(publicFile(name), "utf8");

type Icon = { src: string; sizes: string; type: string; purpose?: string };

function pngSize(buffer: Buffer) {
  expect(buffer.subarray(1, 4).toString("ascii")).toBe("PNG");
  return { width: buffer.readUInt32BE(16), height: buffer.readUInt32BE(20) };
}

describe("PWA assets stay consistent", () => {
  const manifest = JSON.parse(read("manifest.webmanifest")) as {
    name: string; short_name: string; start_url: string; scope: string; display: string;
    theme_color: string; background_color: string; icons: Icon[];
    share_target?: { action: string; method: string; params: Record<string, string> };
  };

  it("declares an installable standalone app with its own start scope", () => {
    expect(manifest.name).toContain("reno");
    expect(manifest.short_name.length).toBeLessThanOrEqual(12);
    expect(manifest.start_url).toBe("/");
    expect(manifest.scope).toBe("/");
    expect(manifest.display).toBe("standalone");
    expect(manifest.theme_color).toMatch(/^#[0-9a-f]{6}$/i);
    expect(manifest.background_color).toMatch(/^#[0-9a-f]{6}$/i);
    expect(manifest.icons.some((icon) => icon.purpose === "maskable")).toBe(true);
  });

  it("routes Android share-sheet links to the collect page as GET params", () => {
    expect(manifest.share_target).toEqual({
      action: "/collect",
      method: "GET",
      params: { title: "title", text: "text", url: "url" },
    });
  });

  it("ships every declared icon at its declared pixel size", () => {
    for (const icon of manifest.icons) {
      const path = icon.src.replace(/^\//, "");
      const file = publicFile(path);
      expect(statSync(file).size, icon.src).toBeGreaterThan(1000);
      const { width, height } = pngSize(readFileSync(file));
      expect(`${width}x${height}`, icon.src).toBe(icon.sizes);
    }
  });

  it("links the manifest, apple icon and standalone metadata from the shell", () => {
    const html = readFileSync(join(frontendRoot(), "index.html"), "utf8");
    expect(html).toContain('rel="manifest" href="/manifest.webmanifest"');
    expect(html).toContain('rel="apple-touch-icon" href="/icons/apple-touch-icon.png"');
    expect(html).toContain('name="apple-mobile-web-app-capable" content="yes"');
    expect(html).toContain('name="mobile-web-app-capable" content="yes"');
  });

  it("keeps the service worker parseable and away from API responses", () => {
    const source = read("sw.js");
    expect(() => new Function(source)).not.toThrow();
    expect(source).toContain('url.pathname.startsWith("/api/")');
    expect(source).toContain('request.mode === "navigate"');
    for (const path of ["/", "/manifest.webmanifest", "/favicon.svg", "/icons/icon-192.png"]) {
      expect(source, path).toContain(`"${path}"`);
    }
    expect(statSync(publicFile("icons/apple-touch-icon.png")).size).toBeGreaterThan(1000);
  });
});
