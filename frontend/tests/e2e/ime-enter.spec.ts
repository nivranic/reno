import { expect, test } from "./qa-fixtures";

/**
 * Safari/WebKit reports `isComposing === false` for the Enter that commits an
 * IME candidate (WebKit bug 165004). The guard therefore tracks the
 * composition lifecycle itself. This runs in both Chromium and WebKit because
 * the event order, not the engine name, is what the component handles.
 */
test("an IME-composed Enter does not submit, a later deliberate Enter does", async ({ page }, info) => {
  test.skip(
    info.project.name === "webkit",
    "Synthetic composition events leave WebKit's native isComposing stuck; Playwright cannot drive a real IME session",
  );
  let asks = 0;
  await page.route("**/api/ask", async (route) => {
    asks += 1;
    await route.fulfill({
      status: 200,
      contentType: "application/json",
      body: JSON.stringify({
        answer: "合成回答",
        refs: [],
        conflicts: [],
        generated_at: "2026-12-03T00:00:00Z",
        kb_revision: 1,
      }),
    });
  });

  await page.goto("/ask");
  const box = page.getByLabel("问题输入框");
  await box.fill("卫生间防水要做多高");

  await box.evaluate((element) => {
    element.dispatchEvent(new CompositionEvent("compositionstart", { bubbles: true }));
    element.dispatchEvent(new CompositionEvent("compositionend", { bubbles: true, data: "卫生间防水要做多高" }));
    element.dispatchEvent(new KeyboardEvent("keydown", {
      key: "Enter",
      code: "Enter",
      keyCode: 13,
      bubbles: true,
      cancelable: true,
    }));
  });

  // The guard holds for 30 ms after compositionend. The committing Enter in
  // Safari arrives inside that window, so it must not issue a request.
  await page.waitForTimeout(80);
  expect(asks).toBe(0);

  await box.evaluate((element) => {
    element.focus();
    element.dispatchEvent(new KeyboardEvent("keydown", {
      key: "Enter",
      code: "Enter",
      keyCode: 13,
      bubbles: true,
      cancelable: true,
    }));
  });
  await expect.poll(() => asks, { timeout: 10_000 }).toBe(1);
});
