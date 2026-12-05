export type ShareOutcome = "shared" | "copied" | "cancelled" | "unavailable";

/** Never let a page opened with ?token= leak the token through sharing. */
function withoutToken(url: string): string {
  try {
    const parsed = new URL(url);
    if (parsed.searchParams.has("token")) parsed.searchParams.delete("token");
    return parsed.toString();
  } catch {
    return url;
  }
}

/** Share a link with the platform sheet, falling back to the clipboard.
 * navigator.share needs a user gesture and a secure context; on LAN HTTP the
 * clipboard is unavailable too, so the caller must surface "unavailable". */
export async function shareLink(input: { title: string; text?: string; url?: string }): Promise<ShareOutcome> {
  const url = withoutToken(input.url ?? window.location.href);
  if (typeof navigator.share === "function") {
    try {
      await navigator.share({ title: input.title, text: input.text, url });
      return "shared";
    } catch (error) {
      if (error instanceof DOMException && error.name === "AbortError") return "cancelled";
      // NotAllowedError / DataError: fall through to the clipboard fallback.
    }
  }
  try {
    await navigator.clipboard.writeText(url);
    return "copied";
  } catch {
    return "unavailable";
  }
}
