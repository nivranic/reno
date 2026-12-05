/** Play the frozen Python contract through the TypeScript DTO helpers.
 *
 * The JSON under `contracts/` is the single source both sides read. These
 * checks are intentionally narrow: they prove the recorded bodies still fit the
 * production helpers (`checklistShareSelection`, `attachmentReadable`, and the
 * ApiError/errMessage path) rather than re-implementing the backend schema.
 */
import { existsSync, readFileSync, readdirSync, statSync } from "node:fs";
import { join, resolve } from "node:path";
import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { attachmentReadable, checklistShareSelection, type Attachment, type Checklist } from "./personal-api";
import { errMessage } from "@/app/query-utils";

type ContractCase = {
  id: string;
  method: string;
  path: string;
  expected?: { status?: number; body?: Record<string, unknown>; binary?: boolean; body_sha256?: string; byte_size?: number };
  variants?: { name: string; expected?: { status?: number; body?: Record<string, unknown>; same_as?: string } }[];
};

const root = [resolve(process.cwd(), "../contracts/cases"), resolve(process.cwd(), "contracts/cases")]
  .find((candidate) => existsSync(candidate))!;

function jsonFiles(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    return statSync(path).isDirectory() ? jsonFiles(path) : name.endsWith(".json") ? [path] : [];
  });
}

const cases = jsonFiles(root).map((path) => JSON.parse(readFileSync(path, "utf8")) as ContractCase);

describe("frozen contract goldens", () => {
  it("freezes exactly the ten vertical-slice endpoints", () => {
    expect(cases).toHaveLength(10);
    expect(new Set(cases.map((item) => `${item.method} ${item.path}`))).toEqual(new Set([
      "GET /api/capabilities", "GET /api/projects/default", "GET /api/projects/<project_id>/checklists",
      "GET /api/checklists/<checklist_id>", "GET /api/projects/<project_id>/sources",
      "GET /api/attachments/<attachment_id>/file", "POST /api/projects/<project_id>/sources",
      "POST /api/sources/<source_id>/attachments", "POST /api/checklist-items/<item_id>/checks",
      "GET /api/operations/<source_operation_id>",
    ]));
  });

  it("keeps every main response structurally usable", () => {
    const body = (id: string) => cases.find((item) => item.id === id)!.expected!.body!;
    const capabilities = body("reads.capabilities");
    expect(capabilities).toMatchObject({ node_role: "all", primary_epoch: 1, personal_read: true, field_checks: true });
    expect(body("reads.project-default")).toMatchObject({ project: { project_id: "<project_id>", revision: 1 } });
    expect((body("reads.checklists-list").checklists as unknown[]).length).toBeGreaterThan(0);
    const detail = body("reads.checklist-detail").checklist as Record<string, unknown>;
    expect((detail.items as unknown[]).length).toBe(1);
    expect(((detail.items as Record<string, unknown>[])[0].checks as unknown[]).length).toBe(1);
    expect((body("reads.sources-list").sources as unknown[]).length).toBe(1);
    expect(body("writes.create-source")).toMatchObject({ source: { source_type: "site_photo", revision: 1 } });
    expect(body("writes.upload-attachment")).toMatchObject({ attachment: { state: "ready", readable: true } });
    expect(body("writes.append-check")).toMatchObject({ check: { commit_seq: 2, result: "unable_to_verify" }, item: { revision: 1 } });
    expect(body("receipts.operation")).toMatchObject({ response_status: 201, response: { source: { source_type: "site_photo" } } });
    const file = cases.find((item) => item.id === "media.attachment-file")!.expected!;
    expect(file.body_sha256).toMatch(/^[0-9a-f]{64}$/);
    expect(file.byte_size).toBe(76);
  });

  it("decodes the checklist detail body through checklistShareSelection", () => {
    const detail = cases.find((item) => item.id === "reads.checklist-detail")!.expected!.body!;
    const selection = checklistShareSelection(detail.checklist as unknown as Checklist);
    expect(selection).toHaveLength(1);
    expect(selection[0].instance_id).toBe("<checklist_id>");
    expect(selection[0].items[0]).toMatchObject({ revision: 1, last_commit_seq: 1 });
  });

  it("decodes the upload response through attachmentReadable", () => {
    const upload = cases.find((item) => item.id === "writes.upload-attachment")!.expected!.body!;
    expect(attachmentReadable(upload.attachment as unknown as Attachment)).toBe(true);
  });

  it("keeps every recorded error body readable through ApiError", () => {
    const errors = cases.flatMap((item) => [
      ...(item.expected?.status && item.expected.status >= 400 ? [{ ...item.expected, path: item.path }] : []),
      ...(item.variants ?? []).flatMap((variant) => variant.expected?.status && variant.expected.status >= 400
        ? [{ ...variant.expected, path: item.path }] : []),
    ]);
    expect(errors.length).toBeGreaterThan(8);
    for (const error of errors) {
      const body = error.body as { detail?: string; code?: string; current_revision?: number };
      const wrapped = new ApiError(error.status!, body.detail ?? "", error.path, {
        code: body.code, currentRevision: body.current_revision,
      });
      expect(errMessage(wrapped)).toBe(body.detail);
      if (body.code) expect(wrapped.code).toBe(body.code);
    }
  });
});
