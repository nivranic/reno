import { newOperationId } from "@/lib/id";

const MAX_BYTES = 512 * 1024;
const MAX_AGE_MS = 24 * 60 * 60 * 1000;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const encoder = new TextEncoder();

export function isFieldDraftId(value: unknown): value is string {
  return typeof value === "string" && UUID.test(value);
}

function scopePrefix(kind: "draft" | "confirmed", scopeKey: string) {
  return `reno-field-recovery:v1:${kind}:${encodeURIComponent(scopeKey)}:`;
}

function timestamp(value: unknown): number | null {
  return typeof value === "number" && Number.isSafeInteger(value) && value >= 0 ? value : null;
}

function freshTime(value: number | null, now: number): value is number {
  return value !== null && value <= now && now - value < MAX_AGE_MS;
}

function snapshotTime(raw: string | null) {
  if (!raw || raw.length > MAX_BYTES || encoder.encode(raw).length > MAX_BYTES) return null;
  try {
    const value = JSON.parse(raw) as { updated_at?: unknown } | null;
    return timestamp(value?.updated_at);
  } catch {
    return null;
  }
}

function confirmedTime(raw: string | null) {
  return raw !== null && /^\d{1,16}$/.test(raw) ? timestamp(Number(raw)) : null;
}

function entries(storage: Storage, prefix: string) {
  return Object.keys(storage).filter((key) => key.startsWith(prefix) && UUID.test(key.slice(prefix.length)));
}

function prune(storage: Storage, scopeKey: string, now: number) {
  const drafts = scopePrefix("draft", scopeKey);
  for (const key of entries(storage, drafts)) {
    const time = snapshotTime(storage.getItem(key));
    if (time !== null && now - time >= MAX_AGE_MS) storage.removeItem(key);
  }
  const confirmed = scopePrefix("confirmed", scopeKey);
  for (const key of Object.keys(storage)) {
    if (!key.startsWith(confirmed)) continue;
    const [operationId, markerId, extra] = key.slice(confirmed.length).split(":");
    if (extra !== undefined || !UUID.test(operationId) || !UUID.test(markerId)) continue;
    const time = confirmedTime(storage.getItem(key));
    if (time !== null && now - time >= MAX_AGE_MS) storage.removeItem(key);
  }
}

function bestEffort(cleanup: () => void) {
  try { cleanup(); } catch { /* Cleanup failures do not invalidate stored records. */ }
}

function storeVersion(storage: Storage, prefix: string, raw: string, id = newOperationId()) {
  if (!isFieldDraftId(id)) throw new TypeError("无效的现场草稿编号");
  const key = prefix + id;
  if (storage.getItem(key) !== null) throw new Error("现场草稿存储编号已存在");
  storage.setItem(key, raw);
  return id;
}

export function listFieldDraftBackups(scopeKey: string): { id: string; raw: string }[] {
  const storage = window.localStorage;
  const prefix = scopePrefix("draft", scopeKey);
  const now = Date.now();
  return entries(storage, prefix).flatMap((key) => {
    const raw = storage.getItem(key);
    const time = snapshotTime(raw);
    return raw !== null && freshTime(time, now) ? [{ id: key.slice(prefix.length), raw, time }] : [];
  }).sort((a, b) => b.time - a.time || a.id.localeCompare(b.id)).map(({ id, raw }) => ({ id, raw }));
}

export function readFieldDraftBackup(scopeKey: string, id: string): string | null {
  if (!UUID.test(id)) return null;
  const raw = window.localStorage.getItem(scopePrefix("draft", scopeKey) + id);
  return freshTime(snapshotTime(raw), Date.now()) ? raw : null;
}

export function writeFieldDraftBackup(scopeKey: string, raw: string, previousId?: string, backupId?: string): string {
  const now = Date.now();
  if (!freshTime(snapshotTime(raw), now)) throw new TypeError("无效的现场草稿快照");
  const storage = window.localStorage;
  const prefix = scopePrefix("draft", scopeKey);
  if (!previousId) bestEffort(() => prune(storage, scopeKey, now));
  const id = storeVersion(storage, prefix, raw, backupId);
  // A different tab's successor has a different key even if it started from the same snapshot.
  if (previousId && UUID.test(previousId)) bestEffort(() => storage.removeItem(prefix + previousId));
  return id;
}

export function discardFieldDraftBackup(scopeKey: string, id: string) {
  if (UUID.test(id)) window.localStorage.removeItem(scopePrefix("draft", scopeKey) + id);
}

export function fieldOperationConfirmed(scopeKey: string, operationId: string) {
  if (!UUID.test(operationId)) return false;
  const storage = window.localStorage;
  const prefix = scopePrefix("confirmed", scopeKey) + operationId.toLowerCase() + ":";
  const now = Date.now();
  return entries(storage, prefix).some((key) => freshTime(confirmedTime(storage.getItem(key)), now));
}

export function markFieldOperationConfirmed(scopeKey: string, operationId: string) {
  if (!UUID.test(operationId)) throw new TypeError("无效的现场操作编号");
  const storage = window.localStorage;
  const now = Date.now();
  // Repeated confirmation creates a fresh key, so expiry cleanup cannot delete it by using an old observation.
  const prefix = scopePrefix("confirmed", scopeKey) + operationId.toLowerCase() + ":";
  storeVersion(storage, prefix, String(now));
  bestEffort(() => prune(storage, scopeKey, now));
}
