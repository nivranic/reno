import { isFieldDraftId } from "./field-draft-recovery";

const DATABASE = "reno-field-drafts";
const STORE = "field-records";
const MAX_AGE_MS = 24 * 60 * 60 * 1000;
const MAX_BYTES = 512 * 1024;
const OPEN_TIMEOUT_MS = 2000;
const encoder = new TextEncoder();

type RecordKey = { scopeKey: string; id: string; time: number };
type StoredRecord = RecordKey & (
  | { kind: "version"; raw: string | null; previousId?: string }
  | { kind: "confirmed" }
);

export interface StrictFieldScope {
  drafts: { id: string; raw: string }[];
  discardedIds: string[];
  confirmedOperations: string[];
  parents?: Record<string, string>;
}

let opening: Promise<IDBDatabase> | undefined;

function database() {
  if (opening) return opening;
  const pending = new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(DATABASE, 1);
    let unavailable = false;
    const fail = (reason: unknown) => {
      unavailable = true;
      clearTimeout(timer);
      reject(reason);
    };
    const timer = setTimeout(() => fail(new Error("现场草稿存储打开超时")), OPEN_TIMEOUT_MS);
    request.onblocked = () => fail(new Error("现场草稿存储正被其他标签页占用"));
    request.onerror = () => fail(request.error);
    request.onupgradeneeded = () => {
      if (unavailable) {
        request.transaction?.abort();
        return;
      }
      const store = request.result.createObjectStore(STORE, { keyPath: ["scopeKey", "kind", "id"] });
      store.createIndex("scopeKey", "scopeKey");
      store.createIndex("time", "time");
    };
    request.onsuccess = () => {
      clearTimeout(timer);
      const db = request.result;
      if (unavailable) {
        db.close();
        return;
      }
      const forget = () => { if (opening === pending) opening = undefined; };
      db.onclose = forget;
      db.onversionchange = () => { db.close(); forget(); };
      resolve(db);
    };
  });
  opening = pending;
  void pending.catch(() => { if (opening === pending) opening = undefined; });
  return pending;
}

async function transaction<T>(mode: "readonly" | "readwrite", initial: T, enqueue: (store: IDBObjectStore, result: (value: T) => void) => void): Promise<T> {
  const db = await database();
  const tx = db.transaction(STORE, mode, { durability: "strict" });
  return new Promise((resolve, reject) => {
    let value = initial;
    tx.oncomplete = () => resolve(value);
    tx.onabort = () => reject(tx.error ?? new Error("现场草稿存储事务已取消"));
    try {
      if (tx.durability !== "strict") throw new Error("浏览器不支持严格持久化事务");
      enqueue(tx.objectStore(STORE), (next) => { value = next; });
    } catch (error) {
      tx.abort();
      reject(error);
    }
  });
}

function fresh(time: unknown, now: number): time is number {
  return typeof time === "number" && Number.isSafeInteger(time) && time >= 0 && time <= now && now - time < MAX_AGE_MS;
}

function draftTime(raw: string): unknown {
  if (raw.length > MAX_BYTES || encoder.encode(raw).length > MAX_BYTES) return;
  try { return (JSON.parse(raw) as { updated_at?: unknown } | null)?.updated_at; }
  catch { /* Invalid snapshots are never recovered. */ }
}

function prune(store: IDBObjectStore, now: number) {
  const expired = store.index("time").openKeyCursor(IDBKeyRange.upperBound(now - MAX_AGE_MS));
  expired.onsuccess = () => {
    const cursor = expired.result;
    if (cursor) {
      store.delete(cursor.primaryKey);
      cursor.continue();
    }
  };
}

function retireVersions(store: IDBObjectStore, scopeKey: string, ids: string[], now: number) {
  let pending = ids.length;
  if (!pending) prune(store, now);
  for (const id of ids) {
    const request = store.get([scopeKey, "version", id]);
    request.onsuccess = () => {
      const prior = request.result as StoredRecord | undefined;
      const previousId = prior?.kind === "version" ? prior.previousId : undefined;
      store.put({ scopeKey, kind: "version", id, time: now, raw: null, previousId } satisfies StoredRecord);
      // Run expiry after replacing the records so a newly retired ID is not pruned using an older timestamp.
      if (--pending === 0) prune(store, now);
    };
  }
}

export async function readStrictFieldStorage(scopeKey: string): Promise<StrictFieldScope> {
  const empty: StrictFieldScope = { drafts: [], discardedIds: [], confirmedOperations: [], parents: {} };
  return transaction("readonly", empty, (store, result) => {
    const request = store.index("scopeKey").getAll(scopeKey);
    request.onsuccess = () => {
      const now = Date.now();
      const drafts: { id: string; raw: string; time: number }[] = [];
      const discardedIds: string[] = [];
      const confirmedOperations: string[] = [];
      const parents: Record<string, string> = {};
      for (const record of request.result as StoredRecord[]) {
        if (record?.scopeKey !== scopeKey || !isFieldDraftId(record.id) || !fresh(record.time, now)) continue;
        if (record.kind === "confirmed") confirmedOperations.push(record.id);
        else if (record.kind === "version") {
          if (isFieldDraftId(record.previousId) && record.previousId !== record.id) parents[record.id] = record.previousId;
          if (record.raw === null) discardedIds.push(record.id);
          else if (typeof record.raw === "string" && draftTime(record.raw) === record.time) {
            drafts.push({ id: record.id, raw: record.raw, time: record.time });
          }
        }
      }
      drafts.sort((a, b) => b.time - a.time || a.id.localeCompare(b.id));
      result({ drafts: drafts.map(({ id, raw }) => ({ id, raw })), discardedIds, confirmedOperations, parents });
    };
  });
}

export async function commitStrictFieldDraft(scopeKey: string, id: string, raw: string, previousId?: string): Promise<void> {
  const now = Date.now();
  const time = draftTime(raw);
  if (!isFieldDraftId(id) || (previousId !== undefined && (!isFieldDraftId(previousId) || previousId === id)) || !fresh(time, now)) {
    throw new TypeError("无效的现场草稿快照");
  }
  return transaction("readwrite", undefined, (store) => {
    // add() rejects an ID already used by another version or its tombstone.
    store.add({ scopeKey, kind: "version", id, time, raw, previousId } satisfies StoredRecord);
    retireVersions(store, scopeKey, previousId ? [previousId] : [], now);
  });
}

export async function retireStrictFieldDrafts(scopeKey: string, ids: string[], confirmedOperation?: string): Promise<void> {
  if (!ids.every(isFieldDraftId) || (confirmedOperation !== undefined && !isFieldDraftId(confirmedOperation))) {
    throw new TypeError("无效的现场草稿编号");
  }
  const now = Date.now();
  const discarded = [...new Set(ids)];
  return transaction("readwrite", undefined, (store) => {
    if (confirmedOperation) store.put({ scopeKey, kind: "confirmed", id: confirmedOperation.toLowerCase(), time: now } satisfies StoredRecord);
    retireVersions(store, scopeKey, discarded, now);
  });
}
