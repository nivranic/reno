import { useEffect, useRef, useState } from "react";
import type { CheckInput, MutationEnvelope } from "@/lib/personal-api";
import { newOperationId } from "@/lib/id";
import { usePersonalDraft } from "@/features/project/use-personal-draft";
import { discardFieldDraftBackup, fieldOperationConfirmed, isFieldDraftId, listFieldDraftBackups, markFieldOperationConfirmed, writeFieldDraftBackup } from "./field-draft-recovery";
import { commitStrictFieldDraft, readStrictFieldStorage, retireStrictFieldDrafts, type StrictFieldScope } from "./field-draft-indexed-storage";

export interface FieldDraft {
  baseRevision: number; criteriaHash: string; kind: "inspection" | "remediation" | "void";
  result: "pass" | "fail" | "unable_to_verify" | "not_applicable"; note: string;
  observations: Record<string, string>; checkedAt: string; attachments: string[]; sourceId: string;
  filePending?: string; voidTarget?: string; pendingRequest?: MutationEnvelope<CheckInput>;
}
const MAX_BYTES = 512 * 1024;
const LIFETIME = 24 * 60 * 60 * 1000;

type FieldSnapshot = { draft: FieldDraft; backupId?: string; previousId?: string; strictTail?: Promise<string | undefined> };
type SavedDraft = FieldSnapshot & { key: string; strict?: StrictFieldScope | null; saved: boolean; warning: string; recovered?: DraftEnvelope; committed?: boolean };
type DraftEnvelope = { updated_at: number; owner_scope?: string; cleared?: boolean; draft?: FieldDraft; backup_id?: string; previous_backup_id?: string };
const idOf = (value: unknown) => isFieldDraftId(value) ? value : undefined;

function snapshot(draft: FieldDraft, value: DraftEnvelope, backupId: string | undefined): FieldSnapshot {
  return { draft, backupId, previousId: idOf(value.previous_backup_id) };
}

function follows(candidateId: string, previousId: string | undefined, ancestorId: string, parents?: Record<string, string>) {
  const seen = new Set([candidateId]);
  for (let parent = parents?.[candidateId] ?? previousId; parent && !seen.has(parent); parent = parents?.[parent]) {
    if (parent === ancestorId) return true;
    seen.add(parent);
  }
  return false;
}

function parseEnvelope(raw: string): DraftEnvelope | undefined {
  if (raw.length > MAX_BYTES || new TextEncoder().encode(raw).length > MAX_BYTES) return;
  try {
    const value = JSON.parse(raw) as DraftEnvelope | null;
    if (!value || !Number.isSafeInteger(value.updated_at) || value.updated_at < 0) return;
    const age = Date.now() - value.updated_at;
    if (age >= 0 && age < LIFETIME) return value;
  } catch { /* Invalid browser storage is ignored. */ }
}

function confirmed(scopeKey: string, operationId: string, strict?: StrictFieldScope | null) {
  if (strict?.confirmedOperations.includes(operationId.toLowerCase())) return true;
  try { return fieldOperationConfirmed(scopeKey, operationId); }
  catch { return false; } // The original operation can still be queried or replayed by ID.
}

function checkedDraft(value: DraftEnvelope | undefined, ownerScope: string, ownerEpoch: number, scopeKey: string, backupId?: string, strict?: StrictFieldScope | null) {
  const draft = value?.draft;
  if (value?.owner_scope !== ownerScope || value?.cleared || typeof draft?.note !== "string"
    || !Array.isArray(draft.attachments) || !draft.attachments.every((id) => typeof id === "string")
    || !draft.observations || typeof draft.observations !== "object" || Array.isArray(draft.observations)
    || !Object.values(draft.observations).every((entry) => typeof entry === "string")) return;
  if (!Number.isInteger(draft.baseRevision) || typeof draft.criteriaHash !== "string" || typeof draft.sourceId !== "string"
    || typeof draft.checkedAt !== "string" || (draft.checkedAt && !Number.isFinite(new Date(draft.checkedAt).getTime()))
    || !["inspection", "remediation", "void"].includes(draft.kind)
    || !["pass", "fail", "unable_to_verify", "not_applicable"].includes(draft.result)
    || (draft.filePending !== undefined && typeof draft.filePending !== "string")
    || (draft.voidTarget !== undefined && typeof draft.voidTarget !== "string")) return;
  const pending = draft.pendingRequest;
  if (pending && (!isFieldDraftId(pending.operation_id) || !pending.changes || typeof pending.changes !== "object"
    || Array.isArray(pending.changes) || pending.primary_epoch !== ownerEpoch || confirmed(scopeKey, pending.operation_id, strict))) return;
  if (!pending && backupId && confirmed(scopeKey, backupId, strict)) return;
  return draft;
}

function eligibleBackups(scopeKey: string, ownerScope: string, ownerEpoch: number, strict?: StrictFieldScope | null) {
  const versions = new Map<string, {raw: string; committed: boolean}>();
  try {
    for (const { id, raw } of listFieldDraftBackups(scopeKey)) versions.set(id, { raw, committed: false });
  } catch { /* A strict snapshot may still be readable. */ }
  for (const id of strict?.discardedIds ?? []) versions.delete(id);
  for (const { id, raw } of strict?.drafts ?? []) versions.set(id, { raw, committed: true });
  const candidates = Array.from(versions).flatMap(([id, { raw, committed }]) => {
    const value = parseEnvelope(raw);
    const draft = checkedDraft(value, ownerScope, ownerEpoch, scopeKey, id, strict);
    return value && draft ? [{ id, value, draft, committed }] : [];
  });
  const superseded = new Set(candidates.map(({ id, value }) => strict?.parents?.[id] ?? value.previous_backup_id));
  return candidates.filter(({ id }) => !superseded.has(id))
    .sort((a, b) => b.value.updated_at - a.value.updated_at || a.id.localeCompare(b.id));
}

const sessionOnly = "文字已在本标签页暂存，关闭后可能丢失。";
const backupUnconfirmed = "文字已交给浏览器暂存，尚未确认持久化。刚编辑就强制关闭可能丢失更新。";
const retainedInBrowser = "草稿已确认写入此浏览器，可恢复未提交的文字，保留 24 小时。";
const memoryOnly = "浏览器暂存不可用，当前草稿仅在内存；刷新可能丢失，请先确认提交结果。";
const retireWarning = "浏览器暂存暂时无法清除；本次已收到回执，请勿重复提交。";

export function useFieldDraft(libraryId: string, itemId: string, initial: FieldDraft, ownerEpoch = 1, ownerScope = "", describe?: (value: FieldDraft) => string, recoverId?: string) {
  const legacyKey = `reno-reading:v1:${encodeURIComponent(window.location.origin)}:${encodeURIComponent(libraryId)}:field:${itemId}`;
  const key = `${legacyKey}:owner:${encodeURIComponent(ownerScope)}`;
  const scopeKey = JSON.stringify([window.location.origin, libraryId, itemId, ownerEpoch, ownerScope]);
  const canStore = !!ownerScope && ownerScope !== "unavailable";
  const canReadStrict = canStore && typeof indexedDB !== "undefined";
  const [strictRead, setStrictRead] = useState<{ scopeKey: string; value: StrictFieldScope | null }>();
  const strict = strictRead?.scopeKey === scopeKey ? strictRead.value : undefined;
  const loading = canReadStrict && strict === undefined;
  useEffect(() => {
    if (!canReadStrict) return;
    let cancelled = false;
    const store = (value: StrictFieldScope | null) => { if (!cancelled) setStrictRead({ scopeKey, value }); };
    void readStrictFieldStorage(scopeKey).then(store, () => store(null));
    return () => { cancelled = true; };
  }, [canReadStrict, scopeKey]);
  const readSaved = (): SavedDraft => {
    let warning = "";
    const base = { key: scopeKey, strict };
    if (!canStore || loading) return { ...base, draft: initial, saved: false, warning };
    const backups = eligibleBackups(scopeKey, ownerScope, ownerEpoch, strict);
    const restore = (backup: typeof backups[number]): SavedDraft => ({ ...base,
      ...snapshot({ ...initial, ...backup.draft }, backup.value, backup.id),
      saved: true, warning, recovered: backup.value, committed: backup.committed });
    if (recoverId) {
      const selected = backups.find(({ id }) => id === recoverId);
      if (selected) return restore(selected);
      warning = "这份草稿已保存、清除或过期。";
    }
    try {
      let raw = sessionStorage.getItem(key);
      if (!raw) {
        const legacy = sessionStorage.getItem(ownerEpoch === 1 ? legacyKey : `${legacyKey}:primary:${ownerEpoch}`) ?? sessionStorage.getItem(legacyKey);
        const value = legacy ? parseEnvelope(legacy) : undefined;
        if (value) {
          // An epoch or library alone cannot identify the previous primary.
          // Keep old unscoped bytes; only explicit same-owner proof may load.
          if (value.owner_scope === ownerScope) raw = legacy;
          else warning = "旧暂存草稿缺少完整归属证明，未自动载入；原暂存内容保持，请在原实例核对。";
        }
      }
      const value = raw ? parseEnvelope(raw) : undefined;
      const backupId = idOf(value?.backup_id);
      const draft = checkedDraft(value, ownerScope, ownerEpoch, scopeKey, backupId, strict);
      if (value && draft) {
        if (backupId && strict) {
          const descendants = backups.filter((backup) => backup.id === backupId
            || follows(backup.id, idOf(backup.value.previous_backup_id), backupId, strict.parents));
          // Once branches diverge, require an explicit choice between them.
          if (descendants.length === 1) return restore(descendants[0]);
          if (descendants.length > 1) {
            return { ...base, draft: initial, saved: false, warning: "此草稿有多个更新版本，请选择需要恢复的一份。" };
          }
        }
        if (!backupId || !strict?.discardedIds.includes(backupId)) {
          return { ...base, ...snapshot({ ...initial, ...draft }, value, backupId), saved: true, warning };
        }
      }
    } catch { warning = "本标签页暂存不可用。"; }
    return { ...base, draft: initial, saved: false, warning };
  };
  const [saved, setSaved] = useState(readSaved);
  let restored = saved;
  if (saved.key !== scopeKey || saved.strict !== strict) { restored = readSaved(); setSaved(restored); }
  const [storageNotice, setStorageNotice] = useState<{ key: string; text: string }>();
  const announce = (text: string) => setStorageNotice({ key: scopeKey, text });
  const { draft: current, clear: clearMemory, retained, setDraft } = usePersonalDraft<FieldSnapshot>({ scope: ownerScope, key: `check:${itemId}:record`, label: "现场核对记录",
    initial: () => ({ draft: restored.draft, backupId: restored.backupId, previousId: restored.previousId }),
    describe: ({ draft }) => describe?.(draft) ?? `记录说明：${draft.note}\n观察值：${Object.values(draft.observations).join("；")}\n观察时间：${draft.checkedAt}\n附件：${draft.attachments.length} 份\n待上传文件：${draft.filePending ?? ""}` });
  const promoted = useRef("");
  const promoting = !loading && restored.saved && !retained && promoted.current !== scopeKey;
  const presented: FieldSnapshot = promoting ? restored : current;
  const active = useRef({ ...presented, key: scopeKey });
  if (active.current.key !== scopeKey || promoting) active.current = { ...presented, key: scopeKey };
  useEffect(() => {
    if (!promoting) return;
    promoted.current = scopeKey;
    setDraft({ draft: restored.draft, backupId: restored.backupId, previousId: restored.previousId });
    if (restored.recovered) {
      try {
        sessionStorage.setItem(key, JSON.stringify({ ...restored.recovered, backup_id: restored.backupId }));
      } catch { /* The durable original remains available. */ }
    }
  }, [key, scopeKey, restored, promoting, setDraft]);

  const backups = () => {
    if (!canStore || loading || restored.saved || retained) return [];
    try {
      return eligibleBackups(scopeKey, ownerScope, ownerEpoch, strict).map(({ id, value }) => ({ id, time: value.updated_at }));
    } catch { return []; }
  };
  const write = (next: FieldDraft) => {
    const backupId = newOperationId();
    const previous = active.current;
    const previousId = previous.backupId ?? previous.previousId;
    const value: DraftEnvelope = { updated_at: Date.now(), owner_scope: ownerScope, draft: next, backup_id: backupId, previous_backup_id: previousId };
    const raw = JSON.stringify(value);
    const strictAvailable = canReadStrict && strict !== null;
    let backedUp = false;
    let inSession = false;
    try {
      writeFieldDraftBackup(scopeKey, raw, previousId, backupId);
      backedUp = true;
    } catch { /* Keep the last stored version if this write fails. */ }
    try {
      if (new TextEncoder().encode(raw).length > MAX_BYTES) throw new Error("large");
      sessionStorage.setItem(key, raw);
      inSession = true;
    } catch {
      // A tab must not prefer its stale session copy over the newer durable backup.
      try { if (backedUp && !strictAvailable) sessionStorage.removeItem(key); } catch { /* Storage access can be denied. */ }
    }
    // A failed version cannot retire the last committed ancestor. Sequence the
    // writes so another edit can replace that ancestor after a transient failure.
    const knownAncestor = strict?.drafts.some(({ id }) => id === previous.backupId) ? previous.backupId
      : strict?.drafts.some(({ id }) => id === previous.previousId) ? previous.previousId : previousId;
    const predecessor = previous.strictTail ?? Promise.resolve(knownAncestor);
    const commit = strictAvailable ? predecessor.then((id) => commitStrictFieldDraft(scopeKey, backupId, raw, id)) : undefined;
    const strictTail = commit?.then(() => backupId, () => predecessor) ?? previous.strictTail;
    const nextSnapshot = { draft: next, backupId: backedUp || inSession || strictAvailable ? backupId : undefined, previousId, strictTail };
    active.current = { ...nextSnapshot, key: scopeKey };
    setDraft(nextSnapshot);
    const fallback = backedUp ? backupUnconfirmed : inSession ? sessionOnly : memoryOnly;
    announce(strictAvailable ? "正在确认当前草稿已写入浏览器…" : fallback);
    const stillCurrent = () => active.current.key === scopeKey && active.current.backupId === backupId;
    return commit?.then(() => {
      if (stillCurrent()) announce(retainedInBrowser);
    }, (error: unknown) => {
      if (stillCurrent()) announce(fallback);
      throw error;
    });
  };
  const localWriteNotice = storageNotice?.key === scopeKey ? storageNotice.text : "";
  const currentCommitted = presented.backupId && (strict?.drafts.some(({ id }) => id === presented.backupId)
    || (restored.committed && restored.backupId === presented.backupId));
  return { ready: !loading, draft: presented.draft, recovered: !!recoverId && !!restored.recovered,
    notice: localWriteNotice || restored.warning || (currentCommitted ? retainedInBrowser : presented.backupId ? backupUnconfirmed : restored.saved ? sessionOnly : ""), backups: backups(),
    patch: (next: Partial<FieldDraft>) => {
      if (!active.current.draft.pendingRequest) void write({ ...active.current.draft, ...next })?.catch(() => { /* Notice already reflects the fallback. */ });
    },
    keepRequest: (request: MutationEnvelope<CheckInput>) => write({ ...active.current.draft, pendingRequest: request }),
    rejectRequest: () => { void write({ ...active.current.draft, pendingRequest: undefined })?.catch(() => { /* Notice already reflects the fallback. */ }); },
    operationId: () => active.current.backupId,
    clear: () => {
      setDraft({ draft: initial }); clearMemory();
      let failed = false;
      const { backupId, previousId, draft, strictTail } = active.current;
      const operationId = draft.pendingRequest?.operation_id;
      try { if (operationId) markFieldOperationConfirmed(scopeKey, operationId); } catch { failed = true; }
      try { if (backupId) discardFieldDraftBackup(scopeKey, backupId); } catch { failed = true; }
      try { if (previousId) discardFieldDraftBackup(scopeKey, previousId); } catch { failed = true; }
      try { sessionStorage.setItem(key, JSON.stringify({ updated_at: Date.now(), owner_scope: ownerScope, cleared: true })); } catch { failed = true; }
      const ids = [backupId, previousId].filter((id): id is string => !!id);
      const settled = strict && {
        ...strict,
        drafts: strict.drafts.filter(({ id }) => !ids.includes(id)),
        discardedIds: [...strict.discardedIds, ...ids],
        confirmedOperations: operationId ? [...strict.confirmedOperations, operationId.toLowerCase()] : strict.confirmedOperations,
      };
      active.current = { key: scopeKey, draft: initial };
      if (settled) setStrictRead({ scopeKey, value: settled });
      setSaved({ key: scopeKey, strict: settled, draft: initial, saved: false, warning: "" });
      announce(failed ? retireWarning : "");
      if (strict) void (strictTail ?? Promise.resolve(undefined)).then((id) =>
        retireStrictFieldDrafts(scopeKey, id && !ids.includes(id) ? [...ids, id] : ids, operationId)).catch(() => {
        if (active.current.key === scopeKey && !active.current.backupId) announce(retireWarning);
      });
    } };
}
