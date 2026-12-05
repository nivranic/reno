import { beforeEach, expect, it, vi } from "vitest";
import { useQuery } from "@tanstack/react-query";
import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { server } from "@/test/server";
import { renderWithApp } from "@/test/utils";
import { installPersonalFixtures, projectFixture } from "@/features/project/test-fixtures";
import { checklistQuery, personalKeys, type CheckEvent, type Checklist, type CheckInput, type CheckItem, type CheckItemInput, type MutationEnvelope } from "@/lib/personal-api";
import { CheckItemCard } from "./check-item-card";

const original: CheckItem = {
  item_id: "cas-item", instance_id: "cas-list", title: "要修订的个人要求", conditions: { 空间: "卫生间" },
  method_text: "打开表单时的方法", basis_kind: "personal_requirement", criteria_state: "needs_verification",
  criteria: { text: "仍需核实的要求", conditions_confirmed: true, requirement_confirmed: true, unresolved_standard_conflict: true,
    required_observations: [{ key: "observation", label: "现场观察", kind: "text" }] },
  refs: [{ ref_id: "original-ref", target_kind: "atom", target_id: "original-atom", target_fingerprint: "selected-fingerprint", binding_status: "active", snapshot: { claim: "选定时的原文" } }],
  revision: 1, checks: [], current_result: "unchecked", needs_recheck: false, criteria_snapshot_hash: "criteria-v1",
  pass_eligibility: { allowed: false, reasons: ["分歧尚未核实"] },
};
const list = (item: CheckItem): Checklist => ({
  instance_id: item.instance_id, project_id: projectFixture.project_id, title: "并发修订清单", space: "卫生间", stage: "泥瓦",
  revision: 1, state: "active", lifecycle_state: "active", items: [item], progress: { total: 1, complete: 0 },
  created_at: "2026-09-30T00:00:00Z", updated_at: "2026-09-30T00:00:00Z",
});
function savedCheck(item: CheckItem, body: MutationEnvelope<CheckInput>) {
  const checkedAt = "2026-09-30T09:00:00Z";
  const check: CheckEvent = { ...body.changes, result: body.changes.result ?? null, check_id: "one-record",
    item_revision: item.revision, commit_seq: 1, created_at: checkedAt, checked_at: checkedAt };
  const updated = { ...item, checks: [check], current_check: check, current_result: check.result ?? "unchecked" };
  return { check, item: updated, checklist: list(updated), operation_id: body.operation_id };
}
function LiveItem() {
  const query = useQuery(checklistQuery(original.instance_id));
  if (!query.data) return null;
  return <CheckItemCard item={query.data.checklist.items[0]} checklist={query.data.checklist} libraryId="cas-test-library" epoch={1} writable uploadable />;
}
beforeEach(() => { installPersonalFixtures(); sessionStorage.clear(); localStorage.clear(); });

it("opens the record and photo sections when the capture shortcut targets the item", async () => {
  server.use(http.get(`/api/checklists/${original.instance_id}`, () => HttpResponse.json({ checklist: list(original) })));
  renderWithApp(<CheckItemCard item={original} checklist={list(original)} libraryId="cas-test-library" epoch={1} writable uploadable captureEntry />);
  expect(await screen.findByLabelText("记录说明")).toBeVisible();
  expect(screen.getByText(/^照片与附件/).closest("details")).toHaveAttribute("open");
});

it("keeps the edit revision across a background refresh and only rebases after explicit review", async () => {
  let current = structuredClone(original);
  const writes: MutationEnvelope<CheckItemInput>[] = [];
  server.use(
    http.get(`/api/checklists/${original.instance_id}`, () => HttpResponse.json({ checklist: list(current) })),
    http.patch(`/api/checklist-items/${original.item_id}`, async ({ request }) => {
      const body = await request.json() as MutationEnvelope<CheckItemInput>;
      writes.push(body);
      if (body.base_revision !== current.revision) return HttpResponse.json({ detail: "条目已被修改", code: "REVISION_CONFLICT", current_revision: current.revision }, { status: 409 });
      current = { ...current, ...body.changes, refs: current.refs, revision: current.revision + 1 };
      return HttpResponse.json({ item: current, checklist: list(current) });
    }),
  );
  const user = userEvent.setup();
  const { client } = renderWithApp(<LiveItem />);
  await user.click(await screen.findByRole("button", { name: "修订本项" }));
  const editor = within(screen.getByRole("dialog"));
  await user.clear(editor.getByLabelText("检查方法"));
  await user.type(editor.getByLabelText("检查方法"), "本次尚未保存的方法草稿");

  current = { ...current, method_text: "另一个窗口保存的方法", revision: 2 };
  await act(async () => { await client.invalidateQueries({ queryKey: personalKeys.checklist(original.instance_id) }); });
  expect(editor.getByLabelText("检查方法")).toHaveValue("本次尚未保存的方法草稿");
  expect(editor.getByText(/本次草稿基于条目版本 1/)).toBeVisible();
  await user.click(editor.getByRole("button", { name: "确认修订并重新核对" }));
  await editor.findByText(/本次草稿仍保留/);
  expect(writes[0].base_revision).toBe(1);
  expect(current.method_text).toBe("另一个窗口保存的方法");

  await user.click(editor.getByRole("button", { name: "读取服务器当前判据" }));
  await editor.findByRole("heading", { name: "待核对的服务器判据（版本 2）" });
  expect(within(editor.getByLabelText("待核对的服务器判据")).getByLabelText("检查方法")).toHaveValue("另一个窗口保存的方法");
  expect(editor.getByText(/本次草稿基于条目版本 1/)).toBeVisible();
  expect(writes).toHaveLength(1);
  await user.click(editor.getByRole("button", { name: "以已核对版本为基础保留本次草稿" }));
  expect(editor.getByText(/本次草稿基于条目版本 2/)).toBeVisible();
  expect(editor.getByLabelText("检查方法")).toHaveValue("本次尚未保存的方法草稿");
  await user.click(editor.getByRole("button", { name: "确认修订并重新核对" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
  expect(writes.map((write) => write.base_revision)).toEqual([1, 2]);
  expect(current.method_text).toBe("本次尚未保存的方法草稿");
  expect(writes[1].changes.refs).toEqual([{ target_kind: "atom", target_id: "original-atom", target_fingerprint: "selected-fingerprint" }]);
  expect(writes[1].changes.criteria.unresolved_standard_conflict).toBe(true);
});

it("keeps the edit dialog mounted while a write receipt is unknown", async () => {
  server.use(
    http.get(`/api/checklists/${original.instance_id}`, () => HttpResponse.json({ checklist: list(original) })),
    http.patch(`/api/checklist-items/${original.item_id}`, () => HttpResponse.error()),
  );
  const user = userEvent.setup();
  renderWithApp(<LiveItem />);
  await user.click(await screen.findByRole("button", { name: "修订本项" }));
  await user.click(screen.getByRole("button", { name: "确认修订并重新核对" }));
  await screen.findByText(/尚未收到保存回执/);
  await user.keyboard("{Escape}");
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "关闭" }));
  expect(screen.getByRole("dialog")).toBeInTheDocument();
  expect(screen.getByRole("button", { name: "查询提交结果" })).toBeEnabled();
});

it("restores an unconfirmed request after tab storage is lost and clears the backup after its original receipt", async () => {
  const writes: MutationEnvelope<CheckInput>[] = [];
  const receiptReads: string[] = [];
  let current = structuredClone(original);
  let saved: ReturnType<typeof savedCheck> | undefined;
  server.use(
    http.get(`/api/checklists/${original.instance_id}`, () => HttpResponse.json({ checklist: list(current) })),
    http.post(`/api/checklist-items/${original.item_id}/checks`, async ({ request }) => {
      const body = await request.json() as MutationEnvelope<CheckInput>;
      writes.push(body);
      if (saved) {
        if (body.operation_id !== saved.operation_id) return HttpResponse.json({ detail: "原请求已变化" }, { status: 409 });
        return HttpResponse.json(saved);
      }
      saved = savedCheck(current, body);
      current = saved.item;
      return HttpResponse.error();
    }),
    http.get("/api/operations/:id", ({ params }) => {
      receiptReads.push(String(params.id));
      return HttpResponse.json({ detail: "暂未查到回执" }, { status: 404 });
    }),
  );

  const user = userEvent.setup();
  const first = renderWithApp(<LiveItem />);
  await screen.findByRole("button", { name: "修订本项" });
  await user.click(screen.getByText("填写核对、整改或复检记录", { exact: true }));
  await user.type(screen.getByLabelText("记录说明"), "浏览器退出前的现场说明");
  await user.type(screen.getByLabelText("现场观察"), "表面仍有渗水痕迹");
  await user.click(screen.getByRole("button", { name: "保存本次记录" }));
  await screen.findByText(/尚未收到保存回执/);
  expect(writes).toHaveLength(1);
  expect(writes[0]).toMatchObject({ primary_epoch: 1, base_revision: 1, changes: {
    note: "浏览器退出前的现场说明", measurements: [expect.objectContaining({ value: "表面仍有渗水痕迹" })],
  } });
  expect(writes[0].operation_id).toMatch(/^[0-9a-f-]{36}$/);
  first.unmount();
  sessionStorage.clear();

  const second = renderWithApp(<LiveItem />); // Fresh QueryClient with only the browser's durable state.
  await user.click(await screen.findByRole("button", { name: /^恢复现场草稿$/ }));
  await screen.findByText(/尚未收到保存回执/);
  expect(screen.getByLabelText("记录说明")).toHaveValue("浏览器退出前的现场说明");
  expect(screen.getByLabelText("现场观察")).toHaveValue("表面仍有渗水痕迹");
  expect(screen.getByRole("button", { name: "保存本次记录" })).toBeDisabled();
  expect(writes).toHaveLength(1);
  expect(receiptReads).toEqual([]);

  await user.click(screen.getByRole("button", { name: "查询提交结果" }));
  await screen.findByText(/尚未查到回执/);
  expect(receiptReads).toEqual([writes[0].operation_id]);
  expect(writes).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "使用同一请求重试" }));
  await screen.findByText("已收到保存回执，历史与当前结果已更新。", { exact: true });
  expect(writes).toEqual([writes[0], writes[0]]);
  expect(current.checks).toHaveLength(1);
  second.unmount();
  sessionStorage.clear();

  renderWithApp(<LiveItem />);
  await screen.findByRole("button", { name: "修订本项" });
  expect(screen.queryByRole("button", { name: /恢复现场草稿/ })).not.toBeInTheDocument();
  expect(screen.queryByText(/尚未收到保存回执/)).not.toBeInTheDocument();
  expect(screen.getByLabelText("记录说明")).toHaveValue("");
  expect(writes).toHaveLength(2);
});

it("uses one operation ID when two fresh tabs restore the same unsent field draft", async () => {
  const writes: MutationEnvelope<CheckInput>[] = [];
  const receiptReads: string[] = [];
  let saved: ReturnType<typeof savedCheck> | undefined;
  server.use(
    http.get(`/api/checklists/${original.instance_id}`, () => HttpResponse.json({ checklist: saved?.checklist ?? list(original) })),
    http.post(`/api/checklist-items/${original.item_id}/checks`, async ({ request }) => {
      const body = await request.json() as MutationEnvelope<CheckInput>;
      writes.push(body);
      if (saved) return HttpResponse.json({ detail: "同一编号已有不同内容", code: "IDEMPOTENCY_KEY_REUSED" }, { status: 409 });
      saved = savedCheck(original, body);
      return HttpResponse.error();
    }),
    http.get("/api/operations/:id", ({ params }) => {
      receiptReads.push(String(params.id));
      return saved && params.id === saved.operation_id
        ? HttpResponse.json({ operation_id: params.id, response: saved })
        : HttpResponse.json({ detail: "尚未查到回执" }, { status: 404 });
    }),
  );

  const clock = Date.now();
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(clock);
  try {
    const user = userEvent.setup();
    const open = async (card: ReturnType<typeof within>) => {
      const observation = card.getByLabelText("现场观察");
      if (!(observation.closest("details")?.open)) await user.click(card.getByText("填写核对、整改或复检记录", { exact: true }));
    };
    const seed = renderWithApp(<LiveItem />);
    const seedCard = within(seed.container);
    await seedCard.findByRole("button", { name: "修订本项" });
    await open(seedCard);
    await user.type(seedCard.getByLabelText("现场观察"), "同一份待核对的观察");
    seed.unmount();
    sessionStorage.clear();

    const first = renderWithApp(<LiveItem />);
    const firstCard = within(first.container);
    await user.click(await firstCard.findByRole("button", { name: /^恢复现场草稿$/ }));
    await open(firstCard);
    sessionStorage.clear();
    const second = renderWithApp(<LiveItem />);
    const secondCard = within(second.container);
    await user.click(await secondCard.findByRole("button", { name: /^恢复现场草稿$/ }));
    await open(secondCard);
    expect(writes).toHaveLength(0);
    await user.click(firstCard.getByRole("button", { name: "保存本次记录" }));
    await firstCard.findByText(/尚未收到保存回执/);

    vi.setSystemTime(clock + 5000); // Each tab supplies its own default observation time.
    await user.click(secondCard.getByRole("button", { name: "保存本次记录" }));
    const query = await secondCard.findByRole("button", { name: "查询提交结果" });
    await waitFor(() => expect(writes).toHaveLength(2));
    await waitFor(() => expect(query).toBeEnabled());
    expect(writes[1].operation_id).toBe(writes[0].operation_id);
    expect(writes[1].changes.measurements[0].measured_at).not.toBe(writes[0].changes.measurements[0].measured_at);
    expect(secondCard.getByRole("button", { name: "保存本次记录" })).toBeDisabled();
    expect(receiptReads).toEqual([]);
    await user.click(query);
    await waitFor(() => expect(secondCard.queryByRole("button", { name: "查询提交结果" })).not.toBeInTheDocument());
    expect(secondCard.getByLabelText("现场观察")).toHaveValue("");
    expect(receiptReads).toEqual([writes[0].operation_id]);
    expect(writes).toHaveLength(2);
    expect(saved?.item.checks).toHaveLength(1);
  } finally {
    vi.useRealTimers();
  }
});
