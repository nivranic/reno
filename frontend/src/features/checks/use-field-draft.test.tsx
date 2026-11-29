import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, renderHook, waitFor } from "@testing-library/react";
import { QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { makeTestQueryClient } from "@/test/utils";
import { usePersonalDraftArchive } from "@/features/project/use-personal-draft";
import { commitStrictFieldDraft, readStrictFieldStorage, retireStrictFieldDrafts } from "./field-draft-indexed-storage";
import { writeFieldDraftBackup } from "./field-draft-recovery";
import { useFieldDraft, type FieldDraft } from "./use-field-draft";

vi.mock("./field-draft-indexed-storage", () => ({
  readStrictFieldStorage: vi.fn(), commitStrictFieldDraft: vi.fn(), retireStrictFieldDrafts: vi.fn(),
}));

const initial: FieldDraft = { baseRevision: 1, criteriaHash: "criteria", kind: "inspection", result: "unable_to_verify", note: "", observations: {}, checkedAt: "", attachments: [], sourceId: "" };
const scope = (primary: string, epoch = 1) => JSON.stringify(["local", "library", epoch, primary, "instance", null, null, true, true, true, true]);
const request = { operation_id: "11111111-1111-4111-8111-111111111111", primary_epoch: 1, base_revision: 1, changes: { record_kind: "inspection" as const, result: "unable_to_verify" as const, measurements: [], note: "原观察", attachment_refs: [], criteria_snapshot_hash: "criteria" } };
function setup(owner = scope("first"), epoch = 1, recoverId?: string) {
  const client = makeTestQueryClient();
  return renderHook(({ owner, epoch }) => ({ record: useFieldDraft("library", "item", initial, epoch, owner, undefined, recoverId), archive: usePersonalDraftArchive() }), {
    initialProps: { owner, epoch }, wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  });
}
beforeEach(() => {
  sessionStorage.clear(); localStorage.clear();
  vi.mocked(readStrictFieldStorage).mockReset();
  vi.mocked(commitStrictFieldDraft).mockReset().mockResolvedValue(undefined);
  vi.mocked(retireStrictFieldDrafts).mockReset().mockResolvedValue(undefined);
});
afterEach(() => { vi.unstubAllGlobals(); });

type StrictScope = Awaited<ReturnType<typeof readStrictFieldStorage>>;
const oldBackup = "22222222-2222-4222-8222-222222222222";
const committedBackup = "33333333-3333-4333-8333-333333333333";
const firstOwner = scope("first");
const firstStorageScope = JSON.stringify([window.location.origin, "library", "item", 1, firstOwner]);
const sessionKey = () => `reno-reading:v1:${encodeURIComponent(window.location.origin)}:library:field:item:owner:${encodeURIComponent(firstOwner)}`;
const olderSession = (draft: FieldDraft) => JSON.stringify({ updated_at: Date.now() - 100, owner_scope: firstOwner, draft, backup_id: oldBackup });
const committedDraft = (draft: FieldDraft) => ({ id: committedBackup, raw: JSON.stringify({ updated_at: Date.now(), owner_scope: firstOwner, draft, previous_backup_id: oldBackup }) });

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((accept) => { resolve = accept; });
  return { promise, resolve };
}

function waitForStrictRead() {
  vi.stubGlobal("indexedDB", {});
  const read = deferred<StrictScope>();
  vi.mocked(readStrictFieldStorage).mockReturnValueOnce(read.promise);
  return read.resolve;
}

it("restores the committed Chinese text over an older session from the same draft", async () => {
  const resolve = waitForStrictRead();
  sessionStorage.setItem(sessionKey(), olderSession({ ...initial, note: "水面无变化，附件尚未shang chuan" }));
  const view = setup();

  await act(async () => resolve({ drafts: [committedDraft({ ...initial, note: "水面无变化，附件尚未上传。" })], discardedIds: [oldBackup], confirmedOperations: [] }));

  expect(readStrictFieldStorage).toHaveBeenCalledWith(firstStorageScope);
  expect(view.result.current.record.draft.note).toBe("水面无变化，附件尚未上传。");
  expect(view.result.current.record.operationId()).toBe(committedBackup);
  expect(view.result.current.archive.drafts[0].text).toContain("附件尚未上传。");
});

it("leaves an active edit intact when the committed recovery data arrives", async () => {
  const resolve = waitForStrictRead();
  sessionStorage.setItem(sessionKey(), olderSession({ ...initial, note: "较早的现场说明" }));
  const view = setup();
  act(() => view.result.current.record.patch({ note: "本次正在编辑的观察" }));

  await act(async () => resolve({ drafts: [committedDraft({ ...initial, note: "上次已提交的草稿版本" })], discardedIds: [oldBackup], confirmedOperations: [] }));

  expect(readStrictFieldStorage).toHaveBeenCalledWith(firstStorageScope);
  expect(view.result.current.record.draft.note).toBe("本次正在编辑的观察");
  expect(view.result.current.archive.drafts[0].text).toContain("本次正在编辑的观察");
});

it("requires a choice when an older session has multiple committed descendants", async () => {
  const intermediate = "44444444-4444-4444-8444-444444444444";
  const otherBranch = "55555555-5555-4555-8555-555555555555";
  const first = { ...initial, note: "当前标签的闭水观察" };
  const second = { ...initial, note: "另一个标签的闭水观察" };
  const version = (id: string, previousId: string, draft: FieldDraft) => ({
    id,
    raw: JSON.stringify({ updated_at: Date.now(), owner_scope: firstOwner, draft, previous_backup_id: previousId }),
  });
  const snapshot = {
    drafts: [version(committedBackup, intermediate, first), version(otherBranch, oldBackup, second)],
    discardedIds: [oldBackup, intermediate], confirmedOperations: [],
    parents: { [committedBackup]: intermediate, [intermediate]: oldBackup, [otherBranch]: oldBackup },
  };
  vi.stubGlobal("indexedDB", {});
  vi.mocked(readStrictFieldStorage).mockResolvedValue(snapshot);
  sessionStorage.setItem(sessionKey(), olderSession({ ...initial, note: "较早的闭水观察" }));
  const view = setup();

  await waitFor(() => expect(view.result.current.record.backups).toEqual(expect.arrayContaining([
    { id: committedBackup, time: expect.any(Number) }, { id: otherBranch, time: expect.any(Number) },
  ])));
  expect(view.result.current.record.draft).toEqual(initial);
  view.unmount();

  vi.mocked(readStrictFieldStorage).mockResolvedValue({ ...snapshot, drafts: snapshot.drafts.slice(0, 1) });
  const single = setup();
  await waitFor(() => expect(single.result.current.record.draft).toEqual(first));
  single.unmount();

  vi.mocked(readStrictFieldStorage).mockResolvedValue({ drafts: [], discardedIds: [], confirmedOperations: [] });
  sessionStorage.setItem(sessionKey(), olderSession({ ...initial, note: "较早的闭水观察" }));
  for (const backup of [version(committedBackup, oldBackup, first), version(otherBranch, oldBackup, second)]) {
    writeFieldDraftBackup(firstStorageScope, backup.raw, oldBackup, backup.id);
  }
  const uncommitted = setup();
  await waitFor(() => expect(uncommitted.result.current.record.backups).toHaveLength(2));
  expect(uncommitted.result.current.record.draft).toEqual(initial);
});

it("keeps a still-active session sibling beside an unrelated committed descendant", async () => {
  const sibling = "55555555-5555-4555-8555-555555555555";
  const sessionDraft = { ...initial, note: "独立标签正在核对地面" };
  const descendant = committedDraft({ ...initial, note: "另一个标签核对墙面" });
  vi.stubGlobal("indexedDB", {});
  vi.mocked(readStrictFieldStorage).mockResolvedValue({
    drafts: [descendant], discardedIds: [oldBackup], confirmedOperations: [],
    parents: { [committedBackup]: oldBackup, [sibling]: oldBackup },
  });
  sessionStorage.setItem(sessionKey(), JSON.stringify({
    updated_at: Date.now() - 100, owner_scope: firstOwner, draft: sessionDraft,
    backup_id: sibling, previous_backup_id: oldBackup, lineage_id: oldBackup,
  }));
  const view = setup();

  await waitFor(() => expect(view.result.current.record.ready).toBe(true));
  expect(view.result.current.record.draft).toEqual(sessionDraft);
  expect(view.result.current.record.operationId()).toBe(sibling);
});

it("waits for the current edit's commit after an older commit completes", async () => {
  vi.stubGlobal("indexedDB", {});
  vi.mocked(readStrictFieldStorage).mockResolvedValue({ drafts: [], discardedIds: [], confirmedOperations: [] });
  const earlier = deferred<void>();
  const latest = deferred<void>();
  vi.mocked(commitStrictFieldDraft).mockReturnValueOnce(earlier.promise).mockReturnValueOnce(latest.promise);
  const view = setup();

  act(() => view.result.current.record.patch({ note: "早一版的现场观察" }));
  await waitFor(() => expect(commitStrictFieldDraft).toHaveBeenCalledTimes(1));
  act(() => view.result.current.record.patch({ note: "防水层现场观察完成" }));
  const waiting = view.result.current.record.notice;
  expect(waiting).toContain("正在确认");

  await act(async () => earlier.resolve(undefined));
  await waitFor(() => expect(commitStrictFieldDraft).toHaveBeenCalledTimes(2));
  expect(view.result.current.record.notice).toBe(waiting);
  expect(view.result.current.record.draft.note).toBe("防水层现场观察完成");

  await act(async () => latest.resolve(undefined));
  expect(view.result.current.record.notice).toContain("已确认写入此浏览器");
});

it("recovers over a stale session using the last successful strict commit after an aborted edit", async () => {
  vi.stubGlobal("indexedDB", {});
  vi.mocked(readStrictFieldStorage).mockResolvedValue({ drafts: [], discardedIds: [], confirmedOperations: [] });
  const editor = setup();
  await waitFor(() => expect(editor.result.current.record.ready).toBe(true));
  act(() => editor.result.current.record.patch({ note: "最早确认的观察" }));
  await waitFor(() => expect(editor.result.current.record.notice).toContain("已确认写入此浏览器"));
  const savedId = editor.result.current.record.operationId()!;
  const savedSession = sessionStorage.getItem(sessionKey())!;
  expect(JSON.parse(savedSession).backup_id).toBe(savedId);

  const setItem = Storage.prototype.setItem;
  const failure = vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
    if (this === sessionStorage) throw new DOMException("Session writes denied", "SecurityError");
    setItem.call(this, key, value);
  });
  try {
    vi.mocked(commitStrictFieldDraft).mockRejectedValueOnce(new DOMException("Transaction aborted", "AbortError"));
    act(() => editor.result.current.record.patch({ note: "事务中止时的观察" }));
    await waitFor(() => expect(editor.result.current.record.notice).toContain("尚未确认持久化"));
    const abortedId = editor.result.current.record.operationId()!;
    act(() => editor.result.current.record.patch({ note: "下一次事务确认后的观察" }));
    await waitFor(() => expect(editor.result.current.record.notice).toContain("已确认写入此浏览器"));
    const latestId = editor.result.current.record.operationId()!;
    expect(commitStrictFieldDraft).toHaveBeenLastCalledWith(firstStorageScope, latestId, expect.any(String), savedId);
    const [, , raw] = vi.mocked(commitStrictFieldDraft).mock.calls.at(-1)!;
    editor.unmount();

    localStorage.clear();
    setItem.call(sessionStorage, sessionKey(), savedSession);
    vi.mocked(readStrictFieldStorage).mockResolvedValue({
      drafts: [{ id: latestId, raw: JSON.stringify({ ...JSON.parse(raw), previous_backup_id: abortedId }) }],
      discardedIds: [savedId], confirmedOperations: [], parents: { [latestId]: savedId },
    });
    const reopened = setup();
    await waitFor(() => expect(reopened.result.current.record.draft.note).toBe("下一次事务确认后的观察"));
    expect(reopened.result.current.record.operationId()).toBe(latestId);
  } finally { failure.mockRestore(); }
});

it("offers a committed cold draft and retires it after the original request is confirmed", async () => {
  vi.stubGlobal("indexedDB", {});
  const draft = { ...initial, note: "恢复尚未确认的现场说明", pendingRequest: request };
  const snapshot = { drafts: [committedDraft(draft)], discardedIds: [oldBackup], confirmedOperations: [] };
  vi.mocked(readStrictFieldStorage).mockResolvedValue(snapshot);
  const cold = setup();
  await waitFor(() => expect(cold.result.current.record.backups).toEqual([{ id: committedBackup, time: expect.any(Number) }]));
  expect(cold.result.current.record.draft.note).toBe("");
  cold.unmount();

  const recovered = setup(firstOwner, 1, committedBackup);
  await waitFor(() => expect(recovered.result.current.record.draft).toEqual(draft));
  expect(recovered.result.current.record.operationId()).toBe(committedBackup);
  act(() => recovered.result.current.record.clear());
  await waitFor(() => expect(retireStrictFieldDrafts).toHaveBeenCalledWith(firstStorageScope, expect.arrayContaining([committedBackup]), request.operation_id));
  expect(recovered.result.current.record.draft.pendingRequest).toBeUndefined();
  expect(recovered.result.current.archive.drafts).toHaveLength(0);
  recovered.unmount();

  localStorage.clear();
  sessionStorage.setItem(sessionKey(), olderSession(draft));
  const resolve = waitForStrictRead();
  const oldTab = setup();
  await act(async () => resolve({ drafts: [], discardedIds: [oldBackup, committedBackup], confirmedOperations: [request.operation_id] }));
  expect(oldTab.result.current.record.backups).toEqual([]);
  expect(oldTab.result.current.record.draft).toEqual(initial);
});

it("keeps all entered fields and the original pending request under its complete owner", async () => {
  const view = setup();
  expect(view.result.current.archive.drafts).toHaveLength(0);
  act(() => view.result.current.record.patch({ note: "原观察", observations: { height: "120" }, attachments: ["attachment"], checkedAt: "2026-10-07T12:00", sourceId: "source", filePending: "现场.jpg", pendingRequest: request }));
  const originalKey = Object.keys(sessionStorage).find((key) => key.includes(":owner:"))!;
  const originalBytes = sessionStorage.getItem(originalKey);
  view.rerender({ owner: scope("second"), epoch: 1 });
  expect(view.result.current.record.draft).toMatchObject({ note: "", observations: {}, attachments: [], sourceId: "" });
  expect(view.result.current.record.draft.pendingRequest).toBeUndefined();
  expect(sessionStorage.getItem(originalKey)).toBe(originalBytes);
  expect(view.result.current.archive.drafts[0].text).toContain("原观察");
  view.rerender({ owner: scope("first", 2), epoch: 2 });
  expect(view.result.current.record.draft.pendingRequest).toBeUndefined();
  view.rerender({ owner: scope("first"), epoch: 1 });
  await waitFor(() => expect(view.result.current.record.draft).toMatchObject({ note: "原观察", observations: { height: "120" }, attachments: ["attachment"], checkedAt: "2026-10-07T12:00", sourceId: "source", filePending: "现场.jpg", pendingRequest: request }));
});

it("restores a same-owner session with all fields and clears only after confirmed success", async () => {
  const first = setup();
  act(() => first.result.current.record.patch({ note: "刷新后仍核对", observations: { text: "观察原文" }, sourceId: "source", pendingRequest: request }));
  first.unmount();
  const second = setup();
  await waitFor(() => expect(second.result.current.record.draft).toMatchObject({ note: "刷新后仍核对", observations: { text: "观察原文" }, sourceId: "source", pendingRequest: request }));
  expect(second.result.current.archive.drafts[0].text).toContain("刷新后仍核对");
  act(() => second.result.current.record.clear());
  expect(second.result.current.archive.drafts).toHaveLength(0);
  expect(second.result.current.record.draft.pendingRequest).toBeUndefined();
  second.unmount();
  const third = setup();
  expect(third.result.current.record.draft.note).toBe("");
  expect(third.result.current.archive.drafts).toHaveLength(0);
});

it("offers a cold backup only to its owner and does not revive a confirmed pending request from an old tab", () => {
  const first = setup();
  act(() => first.result.current.record.patch({ note: "冷启动前的观察", filePending: "现场.jpg", pendingRequest: request }));
  const sessionKey = Object.keys(sessionStorage).find((key) => key.includes(":owner:"))!;
  const oldSession = sessionStorage.getItem(sessionKey)!;
  first.unmount();
  sessionStorage.clear();

  const foreign = setup(scope("second"));
  expect(foreign.result.current.record.backups).toEqual([]);
  foreign.unmount();
  const cold = setup();
  expect(cold.result.current.record.draft.note).toBe("");
  const [{ id }] = cold.result.current.record.backups;
  cold.unmount();

  const recovered = setup(scope("first"), 1, id);
  expect(recovered.result.current.record.draft).toMatchObject({ note: "冷启动前的观察", filePending: "现场.jpg", pendingRequest: request });
  act(() => recovered.result.current.record.clear());
  recovered.unmount();
  sessionStorage.setItem(sessionKey, oldSession);
  const oldTab = setup();
  expect(oldTab.result.current.record.backups).toEqual([]);
  expect(oldTab.result.current.record.draft.pendingRequest).toBeUndefined();
  expect(oldTab.result.current.record.draft.note).toBe("");
});

it("preserves an unscoped legacy record without admitting it on epoch alone", () => {
  const key = `reno-reading:v1:${encodeURIComponent(window.location.origin)}:library:field:item`;
  const bytes = JSON.stringify({ updated_at: Date.now(), draft: { ...initial, note: "无法证明原主实例", pendingRequest: request } });
  sessionStorage.setItem(key, bytes);
  const view = setup();
  expect(view.result.current.record.draft.note).toBe("");
  expect(view.result.current.record.draft.pendingRequest).toBeUndefined();
  expect(view.result.current.record.notice).toContain("缺少完整归属证明");
  expect(sessionStorage.getItem(key)).toBe(bytes);
  expect(view.result.current.archive.drafts).toHaveLength(0);
});

it("keeps newer memory after a session write fails and never promotes the stale session over it", async () => {
  const client = makeTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const useDraftWithArchive = () => ({ record: useFieldDraft("library", "item", initial, 1, scope("first")), archive: usePersonalDraftArchive() });
  const first = renderHook(useDraftWithArchive, { wrapper });
  act(() => first.result.current.record.patch({ note: "已暂存的旧观察" }));
  const key = Object.keys(sessionStorage).find((key) => key.includes(":owner:"))!;
  const oldBytes = sessionStorage.getItem(key);
  const failure = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("session unavailable"); });
  try {
    act(() => first.result.current.record.patch({ note: "只在内存的更新观察" }));
    expect(first.result.current.record.notice).toContain("暂存不可用");
    expect(sessionStorage.getItem(key)).toBe(oldBytes);
  } finally { failure.mockRestore(); }
  first.unmount();
  const second = renderHook(useDraftWithArchive, { wrapper });
  await waitFor(() => expect(second.result.current.record.draft.note).toBe("只在内存的更新观察"));
  expect(second.result.current.archive.drafts[0].text).toContain("只在内存的更新观察");
  expect(sessionStorage.getItem(key)).toBe(oldBytes);
});

it("offers the last saved backup after a quota failure and replaces it when storage recovers", () => {
  vi.stubGlobal("indexedDB", undefined);
  let quotaExceeded = false;
  const setItem = Storage.prototype.setItem;
  const failure = vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
    if (this === sessionStorage) throw new DOMException("Session writes denied", "SecurityError");
    if (this === localStorage && quotaExceeded) throw new DOMException("Quota exceeded", "QuotaExceededError");
    setItem.call(this, key, value);
  });
  try {
    const editor = setup();
    act(() => editor.result.current.record.patch({ note: "成功暂存的现场观察" }));
    const savedId = editor.result.current.record.operationId();
    expect(savedId).toBeTruthy();

    quotaExceeded = true;
    act(() => editor.result.current.record.patch({ note: "仅留在当前标签页的追加观察" }));
    expect(editor.result.current.record.draft.note).toBe("仅留在当前标签页的追加观察");
    expect(sessionStorage.getItem(sessionKey())).toBeNull();
    const cold = setup();
    expect(cold.result.current.record.backups).toEqual([{ id: savedId, time: expect.any(Number) }]);
    cold.unmount();
    const earlier = setup(firstOwner, 1, savedId);
    expect(earlier.result.current.record.draft.note).toBe("成功暂存的现场观察");
    earlier.unmount();

    quotaExceeded = false;
    act(() => editor.result.current.record.patch({ note: "存储恢复后更新的现场观察" }));
    const latestId = editor.result.current.record.operationId();
    expect(latestId).toBeTruthy();
    expect(latestId).not.toBe(savedId);
    expect(sessionStorage.getItem(sessionKey())).toBeNull();
    const restarted = setup();
    expect(restarted.result.current.record.backups).toEqual([{ id: latestId, time: expect.any(Number) }]);
    restarted.unmount();
    const restored = setup(firstOwner, 1, latestId);
    expect(restored.result.current.record.draft.note).toBe("存储恢复后更新的现场观察");
  } finally { failure.mockRestore(); }
});

it("keeps the exact durable snapshot association through an in-app remount when tab storage cannot be written", () => {
  const client = makeTestQueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const mount = () => renderHook(() => useFieldDraft("library", "item", initial, 1, scope("first")), { wrapper });
  const setItem = Storage.prototype.setItem;
  const failure = vi.spyOn(Storage.prototype, "setItem").mockImplementation(function (this: Storage, key, value) {
    if (this === sessionStorage) throw new Error("session unavailable");
    setItem.call(this, key, value);
  });
  try {
    const before = mount();
    act(() => before.result.current.patch({ note: "暂存跨站内导航" }));
    const operationId = before.result.current.operationId()!;
    expect(operationId).toBeTruthy();
    before.unmount();
    const returned = mount();
    expect(returned.result.current.draft.note).toBe("暂存跨站内导航");
    expect(returned.result.current.operationId()).toBe(operationId);
    act(() => returned.result.current.keepRequest({ ...request, operation_id: operationId }));
    act(() => returned.result.current.clear());
    returned.unmount();
    const cold = setup();
    expect(cold.result.current.record.backups).toEqual([]);
  } finally { failure.mockRestore(); }
});
