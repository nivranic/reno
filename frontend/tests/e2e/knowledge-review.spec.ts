import { execFileSync } from "node:child_process";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";
import { readQaManifest } from "./qa-manifest";
import { expect, test } from "./qa-fixtures";

test("atom review binds the shown content and keeps history independently from personal choices", async ({ page, request }, info) => {
  const prior = await (await request.get("/api/reviews?kind=atom&target_id=qa_waterproof_base")).json();
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto("/videos/BVQA00000001");
  const card = page.locator("article:visible").filter({ hasText: "卫生间防水施工前应确认基层" }).first();
  await card.getByRole("button", { name: "人工复核", exact: true }).click();
  await card.getByLabel("复核备注").fill("隔离人工样本：只确认当前内容，仍需核对现场条件");
  await card.getByRole("button", { name: "确认这条知识", exact: true }).click();
  await expect(card.getByText("已人工复核", { exact: true })).toBeVisible();
  await card.getByRole("button", { name: "驳回", exact: true }).click();
  await expect(card.getByText("已人工驳回", { exact: true })).toBeVisible();
  const search = await request.get("/api/search?q=防水&page_size=100");
  expect((await search.json()).results.some((row: { id: string }) => row.id === "qa_waterproof_base")).toBe(false);
  await card.getByRole("button", { name: "清除人工复核", exact: true }).click();
  await expect(card.getByText("尚未人工复核", { exact: true })).toBeVisible();
  await card.locator("summary").filter({ hasText: "查看复核历史" }).click();
  await expect(card.getByText("内容绑定有效", { exact: false })).toHaveCount(prior.reviews.length + 3);
  await page.screenshot({ path: info.outputPath("atom-review-history-desktop.png"), fullPage: true });
});

test("A05 a changed atom keeps its ID and leaves both saved snapshots readable", async ({ page, request }) => {
  const manifest = readQaManifest();
  const atomId = "qa_waterproof_base";
  const videoId = "BVQA00000001";
  const originalClaim = "卫生间防水施工前应确认基层坚实、清洁，阴阳角按选定系统处理。";
  const revisedClaim = "同一条验收样本更新：先核对该基层的实际条件。";
  const note = `A05 复核记录 ${crypto.randomUUID()}`;
  const videoUrl = `/videos/${videoId}`;
  const original = await request.get(`/api/video/${videoId}/events`);
  expect(original.ok()).toBe(true);
  const atom = (await original.json()).atoms.find((item: { id: string }) => item.id === atomId);
  expect(atom).toMatchObject({ claim: originalClaim, target_fingerprint: expect.any(String) });

  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(videoUrl);
  const originalArticle = page.locator("article:visible").filter({ hasText: originalClaim }).first();
  await originalArticle.getByRole("button", { name: "人工复核", exact: true }).click();
  await originalArticle.getByLabel("复核备注").fill(note);
  await originalArticle.getByRole("button", { name: "确认这条知识", exact: true }).click();
  await expect(originalArticle.getByText("已人工复核", { exact: true })).toBeVisible();

  await originalArticle.getByRole("button", { name: "保存个人决定", exact: true }).click();
  const editor = page.getByRole("dialog", { name: "保存个人决定" });
  await editor.getByLabel("个人状态", { exact: true }).selectOption("adopted");
  await editor.getByLabel("我的决定", { exact: true }).fill("暂按旧材料说明安排复核");
  const saved = page.waitForResponse((response) =>
    response.url().endsWith("/decision-cards") && response.request().method() === "POST");
  await editor.getByRole("button", { name: "保存决定", exact: true }).click();
  const receipt = await saved;
  expect(receipt.status()).toBe(201);
  const { card } = await receipt.json();
  expect(card).toMatchObject({ state: "adopted", needs_recheck: false, evidence_refs: [{
    target_kind: "atom", target_id: atomId, target_fingerprint: atom.target_fingerprint,
    binding_status: "active", snapshot: { claim: originalClaim },
  }] });

  const health = await request.get("/api/health");
  expect(health.ok()).toBe(true);
  expect(health.headers()["x-reno-qa-instance"]).toBe(manifest.qa_instance_id);
  expect(health.headers()["x-reno-qa-fixture"]).toBe(manifest.fixture_version);
  const repo = resolve(dirname(fileURLToPath(import.meta.url)), "../../..");
  const python = process.env.RENO_E2E_PYTHON || resolve(repo,
    process.platform === "win32" ? ".venv/Scripts/python.exe" : ".venv/bin/python");
  const env = Object.fromEntries(Object.entries(process.env).filter(([key]) => !key.startsWith("RENO_")
    && !["OPENAI_API_KEY", "ANTHROPIC_API_KEY", "ZHIPU_API_KEY", "ZHIPUAI_API_KEY"].includes(key)));
  // Simulate an external content update in the same verified disposable fixture.
  const replaceClaim = (from: string, to: string) => execFileSync(python, ["-B", "-c", `
from contextlib import closing
from pathlib import Path
import sqlite3
import sys
from scripts.serve_product_fixture import REPO, configure_environment, load_manifest

manifest_path, instance, atom_id, video_id, old_claim, new_claim = sys.argv[1:]
manifest = load_manifest(Path(manifest_path))
if manifest["qa_instance_id"] != instance or Path(manifest["root"]).is_relative_to(REPO):
    raise ValueError("Expected the matching isolated browser fixture")
configure_environment(manifest)
from reno import db

database = Path(manifest["data_dir"]) / "reno.db"
with closing(sqlite3.connect(database.as_uri() + "?mode=rw", uri=True)) as con, con:
    con.row_factory = sqlite3.Row
    con.execute("BEGIN IMMEDIATE")
    identity = con.execute("SELECT value FROM meta WHERE key='qa_instance_id'").fetchone()
    if identity is None or identity[0] != instance:
        raise ValueError("QA database identity changed")
    updated = con.execute(
        "UPDATE knowledge_atom SET claim=? WHERE id=? AND video_id=? AND claim=?",
        (new_claim, atom_id, video_id, old_claim),
    )
    if updated.rowcount != 1:
        raise ValueError("Expected exactly one matching fixture atom")
    db.fts_sync_atoms(con, [atom_id])
`, resolve(manifest.root, "qa-manifest.json"), manifest.qa_instance_id, atomId, videoId, from, to],
    { cwd: repo, env, windowsHide: true, timeout: 15_000 });

  replaceClaim(originalClaim, revisedClaim);
  try {
    await page.reload();
    const revisedArticle = page.locator("article:visible").filter({ hasText: revisedClaim }).first();
    await expect(revisedArticle.getByText("内容变化，待重新复核", { exact: true })).toBeVisible();
    await revisedArticle.getByRole("button", { name: "人工复核", exact: true }).click();
    await revisedArticle.locator("summary").filter({ hasText: "查看复核历史" }).click();
    const review = revisedArticle.getByText(`备注：${note}`, { exact: true }).locator("..");
    await expect(review.getByText("确认这条知识 · 内容已改变，待核对", { exact: true })).toBeVisible();
    await expect(review.getByText(`当时内容：${originalClaim}`, { exact: true })).toBeVisible();

    await page.goto(`/decisions/${card.card_id}`);
    await expect(page.getByText("内容已变化", { exact: true })).toBeVisible();
    await expect(page.getByLabel("个人状态", { exact: true })).toHaveValue("adopted");
    await expect(page.locator("article").getByText(originalClaim, { exact: true })).toBeVisible();
    await page.getByRole("button", { name: "检查并更新依据" }).click();
    const comparison = page.getByRole("dialog", { name: "核对依据变化" });
    await comparison.getByText("查看保存版本与当前版本", { exact: true }).click();
    await expect(comparison.getByText(originalClaim, { exact: true })).toBeVisible();
    await expect(comparison.getByText(revisedClaim, { exact: true })).toBeVisible();
  } finally {
    replaceClaim(revisedClaim, originalClaim);
  }
});
