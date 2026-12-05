import "fake-indexeddb/auto";
import { Blob as NodeBlob, File as NodeFile } from "node:buffer";
import { beforeAll, expect, it, vi } from "vitest";
import { act, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { server } from "@/test/server";
import { renderWithApp } from "@/test/utils";
import { installPersonalFixtures, projectFixture } from "@/features/project/test-fixtures";
import { usePersonalProject } from "@/features/project/use-personal-project";
import { deletePendingAttachment, readPendingAttachment } from "@/lib/pending-attachment-store";
import { AttachmentUploader } from "./attachment-uploader";

beforeAll(() => {
  // jsdom's Blob is not structured-cloneable; fake-indexeddb needs Node's pair.
  Object.defineProperty(globalThis, "Blob", { writable: true, configurable: true, value: NodeBlob });
  Object.defineProperty(globalThis, "File", { writable: true, configurable: true, value: NodeFile });
  Object.defineProperty(URL, "createObjectURL", { writable: true, value: vi.fn(() => "blob:attachment-preview") });
  Object.defineProperty(URL, "revokeObjectURL", { writable: true, value: vi.fn() });
});

function ScopeProbe() {
  const access = usePersonalProject();
  return <span data-testid="scope">{access.scope}</span>;
}

function photo(name = "现场照片.jpg") {
  return new NodeFile([new Uint8Array([0xff, 0xd8, 0xff, 0xd9])], name, { type: "image/jpeg" }) as unknown as File;
}

function uploader(sourceId: string, autoUpload = false) {
  return renderWithApp(<><ScopeProbe /><AttachmentUploader sourceId={sourceId} projectId={projectFixture.project_id} epoch={1} autoUpload={autoUpload} /></>);
}

async function readyScope() {
  await waitFor(() => expect(screen.getByTestId("scope").textContent).not.toBe("unavailable"));
  return screen.getByTestId("scope").textContent!;
}

it("restores a selected but unuploaded photo after the page is torn down and reopened", async () => {
  installPersonalFixtures();
  const sourceId = "44444444-4444-4444-8444-444444444441";
  const key = `source:${sourceId}:attachment`;
  const first = uploader(sourceId);
  const scope = await readyScope();
  try {
    const input = screen.getByLabelText("选择附件");
    await waitFor(() => expect(input).toBeEnabled());
    const user = userEvent.setup();
    await user.upload(input, photo());
    await screen.findByText("文件已暂存在本机，关闭或强杀页面后仍可恢复。");
    const stored = await readPendingAttachment(scope, key);
    expect(stored).toMatchObject({ name: "现场照片.jpg", type: "image/jpeg", size: 4 });

    first.unmount();
    uploader(sourceId);
    expect(await screen.findByText("已从本机恢复待上传文件；上传成功或清除后自动删除。")).toBeVisible();
    expect(await screen.findByText(/待上传：现场照片\.jpg/)).toBeVisible();
    expect(await screen.findByAltText("待上传照片预览")).toBeVisible();
  } finally {
    await deletePendingAttachment(scope, key);
  }
});

it("deletes the local copy after the server confirms the attachment is ready", async () => {
  installPersonalFixtures();
  const sourceId = "44444444-4444-4444-8444-444444444442";
  const key = `source:${sourceId}:attachment`;
  server.use(http.post(`/api/sources/${sourceId}/attachments`, async () => HttpResponse.json({
    attachment: {
      attachment_id: "55555555-5555-4555-8555-555555555555", source_id: sourceId, project_id: projectFixture.project_id,
      sha256: "a".repeat(64), byte_size: 4, media_type: "image/jpeg", original_name: "现场照片.jpg",
      state: "ready", created_at: "2026-12-01T00:00:00Z", target_fingerprint: "fp",
    },
    operation_id: "66666666-6666-4666-8666-666666666666",
  }, { status: 201 })));
  const view = uploader(sourceId);
  const scope = await readyScope();
  try {
    const input = screen.getByLabelText("选择附件");
    await waitFor(() => expect(input).toBeEnabled());
    const user = userEvent.setup();
    await user.upload(input, photo());
    await screen.findByText(/文件已暂存在本机/);
    await user.click(screen.getByRole("button", { name: "上传所选文件" }));
    await screen.findByText("附件已就绪，可用于保存记录。");
    await expect.poll(() => readPendingAttachment(scope, key)).toBeUndefined();
  } finally {
    await deletePendingAttachment(scope, key);
    view.unmount();
  }
});

it("clears the local copy when the user discards the selection", async () => {
  installPersonalFixtures();
  const sourceId = "44444444-4444-4444-8444-444444444443";
  const key = `source:${sourceId}:attachment`;
  uploader(sourceId);
  const scope = await readyScope();
  const input = screen.getByLabelText("选择附件");
  await waitFor(() => expect(input).toBeEnabled());
  const user = userEvent.setup();
  await user.upload(input, photo("放弃.jpg"));
  await screen.findByText(/文件已暂存在本机/);
  await user.click(screen.getByRole("button", { name: "清除待上传文件" }));
  await expect.poll(() => readPendingAttachment(scope, key)).toBeUndefined();
  expect(screen.queryByText(/待上传：放弃\.jpg/)).not.toBeInTheDocument();
});

it("retries a capture-entry upload automatically when the browser comes back online", async () => {
  installPersonalFixtures();
  const sourceId = "44444444-4444-4444-8444-444444444445";
  const key = `source:${sourceId}:attachment`;
  const operations: string[] = [];
  let posts = 0;
  server.use(http.post(`/api/sources/${sourceId}/attachments`, ({ request }) => {
    posts++;
    operations.push(request.headers.get("x-operation-id") ?? "");
    if (posts === 1) return HttpResponse.error();
    return HttpResponse.json({
      attachment: {
        attachment_id: "55555555-5555-4555-8555-555555555555", source_id: sourceId, project_id: projectFixture.project_id,
        sha256: "a".repeat(64), byte_size: 4, media_type: "image/jpeg", original_name: "现场照片.jpg",
        state: "ready", created_at: "2026-12-01T00:00:00Z", target_fingerprint: "fp",
      },
      operation_id: "66666666-6666-4666-8666-666666666666",
    }, { status: 201 });
  }));
  uploader(sourceId, true);
  const scope = await readyScope();
  try {
    const input = screen.getByLabelText("选择附件");
    await waitFor(() => expect(input).toBeEnabled());
    const user = userEvent.setup();
    await user.upload(input, photo());
    await screen.findByText(/尚未收到保存回执/);
    await expect.poll(() => posts).toBe(1);

    await act(async () => { window.dispatchEvent(new Event("online")); });
    await screen.findByText("附件已就绪，可用于保存记录。");
    expect(posts).toBe(2);
    expect(new Set(operations).size).toBe(1);
    await expect.poll(() => readPendingAttachment(scope, key)).toBeUndefined();
  } finally {
    await deletePendingAttachment(scope, key);
  }
});

it("uploads a capture-entry photo without a separate upload click", async () => {
  installPersonalFixtures();
  const sourceId = "44444444-4444-4444-8444-444444444444";
  const key = `source:${sourceId}:attachment`;
  let posts = 0;
  server.use(http.post(`/api/sources/${sourceId}/attachments`, () => {
    posts++;
    return HttpResponse.json({
      attachment: {
        attachment_id: "55555555-5555-4555-8555-555555555555", source_id: sourceId, project_id: projectFixture.project_id,
        sha256: "a".repeat(64), byte_size: 4, media_type: "image/jpeg", original_name: "现场照片.jpg",
        state: "ready", created_at: "2026-12-01T00:00:00Z", target_fingerprint: "fp",
      },
      operation_id: "66666666-6666-4666-8666-666666666666",
    }, { status: 201 });
  }));
  uploader(sourceId, true);
  const scope = await readyScope();
  try {
    const input = screen.getByLabelText("选择附件");
    await waitFor(() => expect(input).toBeEnabled());
    const user = userEvent.setup();
    await user.upload(input, photo());
    await screen.findByText("附件已就绪，可用于保存记录。");
    expect(posts).toBe(1);
    await expect.poll(() => readPendingAttachment(scope, key)).toBeUndefined();
  } finally {
    await deletePendingAttachment(scope, key);
  }
});
