import "fake-indexeddb/auto";
import { Blob as NodeBlob, File as NodeFile } from "node:buffer";
import { expect, it } from "vitest";
import {
  deletePendingAttachment,
  listPendingAttachments,
  readPendingAttachment,
  savePendingAttachment,
} from "./pending-attachment-store";

// jsdom's Blob is not a structured-cloneable built-in, so fake-indexeddb would
// persist `{}`. Node's Blob/File are; the browser path uses the platform pair.
Object.defineProperty(globalThis, "Blob", { writable: true, configurable: true, value: NodeBlob });
Object.defineProperty(globalThis, "File", { writable: true, configurable: true, value: NodeFile });

function file(name: string, type = "image/jpeg", bytes = [1, 2, 3]) {
  return new NodeFile([new Uint8Array(bytes)], name, { type, lastModified: 1_700_000_000_000 }) as unknown as File;
}

function scope(name: string) {
  return JSON.stringify(["local", "library", 1, name]);
}

function openPendingStore(): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const request = indexedDB.open("reno-pending-attachments", 1);
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

it("stores bytes instead of a Blob so WebKit can clone the record", async () => {
  const key = "source:bytes:attachment";
  const blobScope = scope("bytes");
  await savePendingAttachment({ scope: blobScope, key, sourceId: "s", file: file("字节.jpg", "image/jpeg", [4, 5, 6]) });

  const db = await openPendingStore();
  const raw = await new Promise<Record<string, unknown>>((resolve, reject) => {
    const request = db.transaction("pending-attachments", "readonly")
      .objectStore("pending-attachments").get([blobScope, key]);
    request.onsuccess = () => resolve(request.result as Record<string, unknown>);
    request.onerror = () => reject(request.error);
  });
  db.close();

  expect(raw.blob).toBeUndefined();
  expect(Object.prototype.toString.call(raw.bytes)).toBe("[object ArrayBuffer]");
  expect(Array.from(new Uint8Array(raw.bytes as ArrayBuffer))).toEqual([4, 5, 6]);
});

it("still reads a legacy record that stored a Blob/File value", async () => {
  const key = "source:legacy:attachment";
  const blobScope = scope("legacy");
  const db = await openPendingStore();
  await new Promise<void>((resolve, reject) => {
    const tx = db.transaction("pending-attachments", "readwrite");
    tx.objectStore("pending-attachments").put({
      scope: blobScope,
      key,
      sourceId: "s",
      name: "旧记录.jpg",
      type: "image/jpeg",
      size: 3,
      lastModified: 1_700_000_000_000,
      savedAt: Date.now(),
      blob: file("旧记录.jpg"),
    });
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
  });
  db.close();

  const pending = await readPendingAttachment(blobScope, key);
  expect(pending?.name).toBe("旧记录.jpg");
  expect(Array.from(new Uint8Array(await pending!.blob.arrayBuffer()))).toEqual([1, 2, 3]);
});

it("falls back to storing the File when arrayBuffer cannot read it", async () => {
  const key = "source:fallback:attachment";
  const blobScope = scope("fallback");
  const unreadable = file("离线.jpg", "image/jpeg", [7, 8, 9]);
  Object.defineProperty(unreadable, "arrayBuffer", {
    configurable: true,
    value: () => Promise.reject(new DOMException("The I/O read operation failed.", "NotReadableError")),
  });

  await savePendingAttachment({ scope: blobScope, key, sourceId: "s", file: unreadable });

  const db = await openPendingStore();
  const raw = await new Promise<Record<string, unknown>>((resolve, reject) => {
    const request = db.transaction("pending-attachments", "readonly")
      .objectStore("pending-attachments").get([blobScope, key]);
    request.onsuccess = () => resolve(request.result as Record<string, unknown>);
    request.onerror = () => reject(request.error);
  });
  db.close();

  expect(raw.bytes).toBeUndefined();
  expect(raw.blob).toBeTruthy();
  const pending = await readPendingAttachment(blobScope, key);
  expect(Array.from(new Uint8Array(await pending!.blob.arrayBuffer()))).toEqual([7, 8, 9]);
});

it("round-trips a pending file and keeps its identity fields", async () => {
  const key = "source:a:attachment";
  const blobScope = scope("roundtrip");
  await savePendingAttachment({ scope: blobScope, key, sourceId: "33333333-3333-4333-8333-333333333333", file: file("现场.jpg") });

  const pending = await readPendingAttachment(blobScope, key);
  expect(pending).toMatchObject({ scope: blobScope, key, sourceId: "33333333-3333-4333-8333-333333333333",
    name: "现场.jpg", type: "image/jpeg", size: 3, lastModified: 1_700_000_000_000 });
  expect(Array.from(new Uint8Array(await pending!.blob.arrayBuffer()))).toEqual([1, 2, 3]);
});

it("replaces the file for the same key and leaves other scopes alone", async () => {
  const key = "source:b:attachment";
  const first = scope("replace-first");
  const second = scope("replace-second");
  await savePendingAttachment({ scope: first, key, sourceId: "source-b", file: file("旧.jpg") });
  await savePendingAttachment({ scope: first, key, sourceId: "source-b", file: file("新.png", "image/png", [9]) });
  await savePendingAttachment({ scope: second, key, sourceId: "source-b", file: file("另一份.jpg") });

  const replaced = await readPendingAttachment(first, key);
  expect(replaced?.name).toBe("新.png");
  expect(await readPendingAttachment(second, key)).toMatchObject({ name: "另一份.jpg" });
});

it("deletes one record and lists the remaining scope only", async () => {
  const blobScope = scope("delete");
  await savePendingAttachment({ scope: blobScope, key: "k1", sourceId: "s", file: file("一.jpg") });
  await savePendingAttachment({ scope: blobScope, key: "k2", sourceId: "s", file: file("二.jpg") });
  await savePendingAttachment({ scope: scope("delete-other"), key: "k3", sourceId: "s", file: file("三.jpg") });

  expect(await listPendingAttachments(blobScope)).toHaveLength(2);
  await deletePendingAttachment(blobScope, "k1");
  expect(await readPendingAttachment(blobScope, "k1")).toBeUndefined();
  expect((await listPendingAttachments(blobScope)).map((entry) => entry.name)).toEqual(["二.jpg"]);
});

it("uses the file name exactly as the user's browser reported it", async () => {
  const blobScope = scope("names");
  const name = "IMG_0001.HEIC.JPG";
  await savePendingAttachment({ scope: blobScope, key: "k", sourceId: "s", file: file(name) });
  expect((await readPendingAttachment(blobScope, "k"))?.name).toBe(name);
});

it("rejects an unusable scope instead of writing a cross-owner record", async () => {
  await expect(savePendingAttachment({ scope: "unavailable", key: "k", sourceId: "s", file: file("x.jpg") }))
    .rejects.toMatchObject({ code: "INVALID" });
  expect(await readPendingAttachment("unavailable", "k")).toBeUndefined();
  expect(await readPendingAttachment("", "k")).toBeUndefined();
});
