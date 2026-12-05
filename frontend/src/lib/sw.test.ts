import { readFileSync } from "node:fs";
import { join } from "node:path";
import { runInNewContext } from "node:vm";
import { expect, it, vi } from "vitest";

type FakeResponse = { ok: boolean; body: string; text: () => string; json: () => Promise<unknown>; clone: () => FakeResponse };
type WorkerRequest = { method: string; url: string; mode: string };
type WorkerEvent = {
  request?: WorkerRequest;
  respondWith?: (value: Promise<unknown>) => void;
  waitUntil?: (value: Promise<unknown>) => void;
};
type Listener = (event: WorkerEvent) => void;
type Cache = {
  put: (key: unknown, value: FakeResponse) => Promise<void>;
  match: (key: unknown) => Promise<FakeResponse | undefined>;
  addAll: (keys: string[]) => Promise<void>;
};

function response(body: string): FakeResponse {
  const value: FakeResponse = {
    ok: true,
    body,
    text: () => body,
    json: async () => JSON.parse(body),
    clone: () => ({ ...value }),
  };
  return value;
}

function loadWorker(fetchImpl?: (request: WorkerRequest) => Promise<FakeResponse>) {
  const listeners: Record<string, Listener> = {};
  const stores = new Map<string, Map<unknown, FakeResponse>>();
  const impl = fetchImpl ?? (async (request: WorkerRequest) => response(`net:${request.url}`));
  const fetchMock = vi.fn((input: WorkerRequest | string) =>
    impl(typeof input === "string" ? request(new URL(input, "https://reno.example").toString()) : input));
  const cacheFor = (name: string): Cache => {
    let map = stores.get(name);
    if (!map) stores.set(name, (map = new Map()));
    return {
      put: async (key, value) => { map.set(key, value); },
      match: async (key) => map.get(key),
      addAll: async (keys) => { for (const key of keys) map.set(key, await fetchMock(request(key))); },
    };
  };
  const caches = {
    open: async (name: string) => cacheFor(name),
    keys: async () => [...stores.keys()],
    delete: async (name: string) => stores.delete(name),
  };
  const self = {
    location: { origin: "https://reno.example" },
    addEventListener: (type: string, handler: Listener) => { listeners[type] = handler; },
    skipWaiting: vi.fn(async () => {}),
    clients: { claim: vi.fn(async () => {}) },
  };
  const source = readFileSync(join(process.cwd(), "public", "sw.js"), "utf8");
  runInNewContext(source, { self, caches, fetch: fetchMock, URL, Promise, console });
  return { listeners, fetchMock, stores, cacheFor, self };
}

function request(url: string, mode = "cors"): WorkerRequest {
  return { method: "GET", url, mode };
}

function fire(listener: Listener, req: WorkerRequest) {
  let responded: Promise<unknown> | undefined;
  listener({ request: req, respondWith: (value) => { responded = value; } });
  return responded;
}

it("install precaches the shell and takes over", async () => {
  const { listeners, stores, self } = loadWorker();
  let installed: Promise<unknown> | undefined;
  listeners.install({ waitUntil: (value: Promise<unknown>) => { installed = value; } });
  await installed;
  const cache = stores.get("reno-shell-v3")!;
  expect([...cache.keys()]).toEqual(expect.arrayContaining([
    "/", "/manifest.webmanifest", "/favicon.svg", "/icons/icon-192.png", "/icons/apple-touch-icon.png",
  ]));
  expect(self.skipWaiting).toHaveBeenCalledOnce();
});

it("install precaches every build asset listed by the precache manifest", async () => {
  const { listeners, stores } = loadWorker(async (request) => {
    if (request.url.endsWith("/precache-manifest.json")) {
      return response(JSON.stringify({
        assets: ["/assets/lazy-a.js", "/assets/lazy-a.css", "https://other.example/assets/x.js"],
      }));
    }
    return response(`net:${request.url}`);
  });
  let installed: Promise<unknown> | undefined;
  listeners.install({ waitUntil: (value: Promise<unknown>) => { installed = value; } });
  await installed;
  const cache = stores.get("reno-shell-v3")!;
  expect([...cache.keys()]).toEqual(expect.arrayContaining([
    "/assets/lazy-a.js", "/assets/lazy-a.css",
  ]));
  expect([...cache.keys()]).not.toContain("https://other.example/assets/x.js");
});

it("install falls back to the shell's entry assets when the manifest is missing", async () => {
  const { listeners, stores } = loadWorker(async (request) => {
    if (request.url.endsWith("/")) {
      return response('<script src="/assets/index-abc.js"></script><link rel="stylesheet" href="/assets/index-abc.css">');
    }
    return response(`net:${request.url}`);
  });
  let installed: Promise<unknown> | undefined;
  listeners.install({ waitUntil: (value: Promise<unknown>) => { installed = value; } });
  await installed;
  const cache = stores.get("reno-shell-v3")!;
  expect([...cache.keys()]).toEqual(expect.arrayContaining([
    "/assets/index-abc.js", "/assets/index-abc.css",
  ]));
});

it("activate removes older shell caches and claims clients", async () => {
  const { listeners, stores, self } = loadWorker();
  stores.set("reno-shell-v0", new Map());
  stores.set("reno-shell-v3", new Map());
  let activated: Promise<unknown> | undefined;
  listeners.activate({ waitUntil: (value: Promise<unknown>) => { activated = value; } });
  await activated;
  expect(stores.has("reno-shell-v0")).toBe(false);
  expect(stores.has("reno-shell-v3")).toBe(true);
  expect(self.clients.claim).toHaveBeenCalledOnce();
});

it("never intercepts API or cross-origin requests", () => {
  const { listeners, fetchMock } = loadWorker();
  expect(fire(listeners.fetch, request("https://reno.example/api/health"))).toBeUndefined();
  expect(fire(listeners.fetch, request("https://other.example/assets/a.js"))).toBeUndefined();
  expect(fetchMock).not.toHaveBeenCalled();
});

it("serves hashed assets cache-first", async () => {
  const { listeners, fetchMock } = loadWorker();
  const asset = request("https://reno.example/assets/index-abc.js");
  const first = await fire(listeners.fetch, asset);
  expect((first as FakeResponse).body).toBe("net:https://reno.example/assets/index-abc.js");
  expect(fetchMock).toHaveBeenCalledOnce();

  const second = await fire(listeners.fetch, asset);
  expect((second as FakeResponse).body).toBe("net:https://reno.example/assets/index-abc.js");
  expect(fetchMock).toHaveBeenCalledOnce();
});

it("keeps the shell network-first and falls back to it offline", async () => {
  let online = true;
  const { listeners, fetchMock, cacheFor } = loadWorker(async (req) => {
    if (!online) throw new Error("offline");
    return response(`html:${req.url}`);
  });
  await cacheFor("reno-shell-v3").put("/", response("cached-shell"));

  const shell = request("https://reno.example/decisions/1", "navigate");
  const fresh = await fire(listeners.fetch, shell);
  expect((fresh as FakeResponse).body).toBe("html:https://reno.example/decisions/1");
  expect((await cacheFor("reno-shell-v3").match("/"))!.body).toBe("html:https://reno.example/decisions/1");

  online = false;
  const offline = await fire(listeners.fetch, shell);
  expect((offline as FakeResponse).body).toBe("html:https://reno.example/decisions/1");
  expect(fetchMock).toHaveBeenCalledTimes(2);
});
