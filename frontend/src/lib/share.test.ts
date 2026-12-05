import { afterEach, expect, it, vi } from "vitest";
import { shareLink } from "./share";

function setShare(value: unknown) {
  Object.defineProperty(navigator, "share", { value, configurable: true, writable: true });
}
function setClipboard(value: unknown) {
  Object.defineProperty(navigator, "clipboard", { value, configurable: true, writable: true });
}

afterEach(() => {
  Reflect.deleteProperty(navigator, "share");
  Reflect.deleteProperty(navigator, "clipboard");
});

it("uses the platform share sheet when available", async () => {
  const share = vi.fn().mockResolvedValue(undefined);
  setShare(share);
  const writeText = vi.fn();
  setClipboard({ writeText });

  await expect(shareLink({ title: "决定", text: "说明", url: "https://reno.example/decisions/1" }))
    .resolves.toBe("shared");
  expect(share).toHaveBeenCalledWith({ title: "决定", text: "说明", url: "https://reno.example/decisions/1" });
  expect(writeText).not.toHaveBeenCalled();
});

it("treats a dismissed share sheet as cancelled, not as an error", async () => {
  setShare(vi.fn().mockRejectedValue(new DOMException("dismissed", "AbortError")));
  const writeText = vi.fn();
  setClipboard({ writeText });

  await expect(shareLink({ title: "决定", url: "https://reno.example/decisions/1" }))
    .resolves.toBe("cancelled");
  expect(writeText).not.toHaveBeenCalled();
});

it("falls back to the clipboard when share is absent or refused", async () => {
  const writeText = vi.fn().mockResolvedValue(undefined);
  setClipboard({ writeText });

  await expect(shareLink({ title: "决定", url: "https://reno.example/a" })).resolves.toBe("copied");
  expect(writeText).toHaveBeenLastCalledWith("https://reno.example/a");

  setShare(vi.fn().mockRejectedValue(new DOMException("gesture", "NotAllowedError")));
  await expect(shareLink({ title: "决定", url: "https://reno.example/b" })).resolves.toBe("copied");
  expect(writeText).toHaveBeenLastCalledWith("https://reno.example/b");
});

it("never shares an access token from the page URL", async () => {
  setShare(vi.fn().mockResolvedValue(undefined));
  await shareLink({ title: "决定", url: "https://reno.example/decisions/1?token=secret&r=card" });
  expect(navigator.share).toHaveBeenCalledWith({
    title: "决定", text: undefined, url: "https://reno.example/decisions/1?r=card",
  });
});

it("reports unavailable when neither share nor clipboard works", async () => {
  setShare(vi.fn().mockRejectedValue(new DOMException("nope", "NotAllowedError")));
  setClipboard({ writeText: vi.fn().mockRejectedValue(new Error("insecure context")) });

  await expect(shareLink({ title: "决定" })).resolves.toBe("unavailable");
});
