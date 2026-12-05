/** Durable outbox for files that have been selected but not uploaded yet.
 *
 * The uploader used to keep the pending File only in the draft registry, which
 * is memory: a killed tab or a phone process kill lost the photo bytes. This
 * store keeps the exact bytes in IndexedDB so reopening the same source can
 * restore it. Bytes are stored as an ArrayBuffer rather than a Blob/File:
 * some WebKit builds reject Blob/File values in IndexedDB with an
 * "Error preparing Blob/File data" UnknownError, while ArrayBuffer clones
 * reliably; legacy Blob records are still readable. It is deliberately scoped
 * by the personal-data scope: another token/owner never reads these records,
 * and successful uploads delete them. There is no expiry: the queue may only
 * shrink by upload or explicit discard. */
const DATABASE = "reno-pending-attachments";
const STORE = "pending-attachments";
const OPEN_TIMEOUT_MS = 2000;
const MAX_FILE_BYTES = 20 * 1024 * 1024;

export type PendingAttachmentInput = {
  scope: string;
  key: string;
  sourceId: string;
  file: File;
};

export type PendingAttachment = {
  scope: string;
  key: string;
  sourceId: string;
  name: string;
  type: string;
  size: number;
  lastModified: number;
  savedAt: number;
  blob: Blob;
};

export type PendingAttachmentStoreErrorCode = "UNAVAILABLE" | "QUOTA" | "TOO_LARGE" | "INVALID";

export class PendingAttachmentStoreError extends Error {
  readonly code: PendingAttachmentStoreErrorCode;

  constructor(code: PendingAttachmentStoreErrorCode, message: string) {
    super(message);
    this.name = "PendingAttachmentStoreError";
    this.code = code;
  }
}

type StoredPendingAttachment = Omit<PendingAttachment, "blob"> & {
  /** Legacy schema (Blob/File); still readable, no longer written. */
  blob?: Blob;
  /** Current schema: the exact bytes, cloned independently by IndexedDB. */
  bytes?: ArrayBuffer;
};

let opening: Promise<IDBDatabase> | undefined;

function forgetDatabase(instance: Promise<IDBDatabase>) {
  if (opening === instance) opening = undefined;
}

function database(): Promise<IDBDatabase> {
  if (opening) return opening;
  const pending = new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(DATABASE, 1);
    let settled = false;
    const fail = (error: unknown) => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      reject(asStoreError(error));
    };
    const timer = setTimeout(() => fail(new PendingAttachmentStoreError("UNAVAILABLE", "待上传文件存储打开超时")), OPEN_TIMEOUT_MS);
    request.onblocked = () => fail(new PendingAttachmentStoreError("UNAVAILABLE", "待上传文件存储正被其他标签页占用"));
    request.onerror = () => fail(request.error);
    request.onupgradeneeded = () => {
      const store = request.result.createObjectStore(STORE, { keyPath: ["scope", "key"] });
      store.createIndex("scope", "scope");
      store.createIndex("savedAt", "savedAt");
    };
    request.onsuccess = () => {
      if (settled) {
        request.result.close();
        return;
      }
      settled = true;
      clearTimeout(timer);
      const db = request.result;
      db.onclose = () => forgetDatabase(pending);
      db.onversionchange = () => {
        db.close();
        forgetDatabase(pending);
      };
      resolve(db);
    };
  });
  opening = pending;
  void pending.catch(() => forgetDatabase(pending));
  return pending;
}

class OpenTransaction {
  readonly store: IDBObjectStore;
  readonly durable: boolean;
  private readonly done: Promise<void>;
  private settled = false;

  constructor(private readonly tx: IDBTransaction) {
    this.store = tx.objectStore(STORE);
    this.durable = (tx as IDBTransaction & { durability?: IDBTransactionDurability }).durability === "strict";
    this.done = new Promise<void>((resolve, reject) => {
      tx.oncomplete = () => resolve();
      tx.onabort = () => reject(tx.error ?? new Error("待上传文件存储事务已取消"));
    });
    void this.done.catch(() => {
      /* abort() may leave this unobserved; finish() still surfaces it on the live path. */
    });
  }

  finish() {
    return new Promise<void>((resolve, reject) => {
      if (this.settled) return;
      this.settled = true;
      this.done.then(resolve, reject);
    });
  }

  abort() {
    if (this.settled) return;
    this.settled = true;
    try {
      this.tx.abort();
    } catch {
      /* already finished or aborted */
    }
  }
}

function requestResult<T>(request: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    request.onsuccess = () => resolve(request.result);
    request.onerror = () => reject(request.error);
  });
}

async function withStore<T>(mode: IDBTransactionMode, work: (store: IDBObjectStore) => T | Promise<T>): Promise<{ value: T; durable: boolean }> {
  const db = await database();
  const transaction = new OpenTransaction(db.transaction(STORE, mode, { durability: "strict" }));
  try {
    const value = await work(transaction.store);
    await transaction.finish();
    return { value, durable: transaction.durable };
  } catch (error) {
    transaction.abort();
    throw asStoreError(error);
  }
}

function asStoreError(error: unknown): PendingAttachmentStoreError {
  if (error instanceof PendingAttachmentStoreError) return error;
  const name = typeof DOMException !== "undefined" && error instanceof DOMException
    ? error.name
    : (error as { name?: unknown } | null)?.name;
  if (name === "QuotaExceededError") return new PendingAttachmentStoreError("QUOTA", "本机存储空间不足");
  return new PendingAttachmentStoreError("UNAVAILABLE", "本机待上传存储不可用");
}

function usableScope(scope: string) {
  return !!scope && scope !== "unavailable";
}

function asArrayBuffer(value: unknown): ArrayBuffer | undefined {
  if (value instanceof ArrayBuffer) return value;
  if (ArrayBuffer.isView(value)) {
    const view = value as ArrayBufferView;
    return view.buffer.slice(view.byteOffset, view.byteOffset + view.byteLength) as ArrayBuffer;
  }
  // jsdom/fake-indexeddb can clone an ArrayBuffer from another realm, where
  // `instanceof ArrayBuffer` is false but the internal tag is still there.
  if (Object.prototype.toString.call(value) === "[object ArrayBuffer]") return value as ArrayBuffer;
  return undefined;
}

function asPending(value: unknown, scope: string, key: string): PendingAttachment | undefined {
  const record = value as StoredPendingAttachment | null | undefined;
  if (!record || record.scope !== scope || record.key !== key) return undefined;
  if (typeof record.name !== "string" || typeof record.type !== "string") return undefined;
  const bytes = asArrayBuffer(record.bytes);
  const blob = bytes
    ? new Blob([bytes], { type: record.type })
    : record.blob instanceof Blob
      ? record.blob
      : undefined;
  if (!blob) return undefined;
  if (!Number.isFinite(record.size) || record.size <= 0 || record.size !== blob.size) return undefined;
  if (!Number.isFinite(record.lastModified) || !Number.isFinite(record.savedAt)) return undefined;
  if (typeof record.sourceId !== "string" || !usableScope(record.scope)) return undefined;
  return {
    scope: record.scope,
    key: record.key,
    sourceId: record.sourceId,
    name: record.name,
    type: record.type,
    size: record.size,
    lastModified: record.lastModified,
    savedAt: record.savedAt,
    blob,
  };
}

/** Persist one selected file. Re-selecting replaces the pending file in place. */
export async function savePendingAttachment({ scope, key, sourceId, file }: PendingAttachmentInput): Promise<{ durable: boolean }> {
  if (!usableScope(scope) || !key || !sourceId) {
    throw new PendingAttachmentStoreError("INVALID", "草稿范围未就绪，文件只在当前页面保留");
  }
  if (!(file instanceof Blob) || file.size <= 0) {
    throw new PendingAttachmentStoreError("INVALID", "待上传文件为空");
  }
  if (file.size > MAX_FILE_BYTES) {
    throw new PendingAttachmentStoreError("TOO_LARGE", "待上传文件超过本机暂存上限");
  }
  let bytes: ArrayBuffer | undefined;
  try {
    bytes = await file.arrayBuffer();
  } catch {
    // Some WebKit builds refuse to read a File picked while the context is
    // offline (NotReadableError). Keep the File as a fallback: browsers that
    // can clone it still persist the pending selection.
    bytes = undefined;
  }
  if (bytes && bytes.byteLength !== file.size) {
    throw new PendingAttachmentStoreError("UNAVAILABLE", "待上传文件读取不完整");
  }
  const record: StoredPendingAttachment = {
    scope,
    key,
    sourceId,
    name: file.name,
    type: file.type,
    size: file.size,
    lastModified: file.lastModified || Date.now(),
    savedAt: Date.now(),
    ...(bytes ? { bytes } : { blob: file }),
  };
  const { durable } = await withStore("readwrite", (store) => {
    store.put(record);
  });
  return { durable };
}

/** Missing, foreign-scope and corrupted records all read as "nothing stored". */
export async function readPendingAttachment(scope: string, key: string): Promise<PendingAttachment | undefined> {
  if (!usableScope(scope) || !key) return undefined;
  try {
    const { value } = await withStore("readonly", (store) => requestResult(store.get([scope, key])));
    return asPending(value, scope, key);
  } catch {
    return undefined;
  }
}

export async function listPendingAttachments(scope: string): Promise<PendingAttachment[]> {
  if (!usableScope(scope)) return [];
  try {
    const { value } = await withStore("readonly", (store) => requestResult(store.index("scope").getAll(scope)));
    return (value as unknown[]).flatMap((entry) => {
      const record = entry as StoredPendingAttachment | null;
      const pending = record ? asPending(record, scope, record.key) : undefined;
      return pending ? [pending] : [];
    }).sort((left, right) => right.savedAt - left.savedAt);
  } catch {
    return [];
  }
}

export async function deletePendingAttachment(scope: string, key: string): Promise<void> {
  if (!usableScope(scope) || !key) return;
  await withStore("readwrite", (store) => {
    store.delete([scope, key]);
  });
}
