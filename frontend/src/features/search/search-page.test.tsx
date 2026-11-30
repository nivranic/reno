import { describe, expect, it } from "vitest";
import { fireEvent, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import SearchPage from "./search-page";
import { renderWithApp } from "@/test/utils";
import { http, HttpResponse } from "msw";
import { server } from "@/test/server";
import { makeSearch } from "@/mocks/fixtures";

describe("SearchPage (MSW-backed)", () => {
  it("searches on submit and highlights tokens", async () => {
    const user = userEvent.setup();
    renderWithApp(<SearchPage />);
    const input = screen.getByLabelText("搜索知识原子");
    await user.type(input, "防水");
    await user.keyboard("{Enter}");
    await waitFor(() => {
      expect(screen.getByText(/条结果/)).toBeInTheDocument();
    });
    // token highlighting is a <mark>, never raw HTML injection
    expect(document.querySelector("mark")?.textContent).toContain("防水");
    // deep link carries ms
    const link = document.querySelector<HTMLAnchorElement>('a[href*="/videos/"]');
    expect(link?.getAttribute("href")).toMatch(/\/videos\/BVmock000\?t=\d+/);
  });

  it("warns when the results only share stray characters with the query", async () => {
    const row = makeSearch("防水").results[0];
    server.use(http.get("/api/search", () => HttpResponse.json({
      results: [row], total: 1, has_more: false, material_relevance: "weak",
    })));
    renderWithApp(<SearchPage />);
    await userEvent.setup().type(screen.getByLabelText("搜索知识原子"), "贷款利率是多少{Enter}");

    expect(await screen.findByText(/只有个别字面重合，可能不是你要找的内容/)).toBeInTheDocument();
  });

  it("does not warn for an ordinary matching query", async () => {
    const user = userEvent.setup();
    renderWithApp(<SearchPage />);
    await user.type(screen.getByLabelText("搜索知识原子"), "防水");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(screen.getByText(/条结果/)).toBeInTheDocument());
    expect(screen.queryByText(/只有个别字面重合/)).not.toBeInTheDocument();
  });

  it("links an untimed result to the source without a seek and still seeks zero", async () => {
    const row = makeSearch("防水").results[0];
    server.use(http.get("/api/search", () => HttpResponse.json({ results: [
      { ...row, id: "untimed", video: "BVuntimed", video_title: "公开页面", ms: null },
      { ...row, id: "start", video: "BVzero", video_title: "片头", ms: 0 },
      { ...row, id: "legacy-no-source", claim: "旧版无来源结果", video: null, video_title: "", ms: 0 },
    ] })));
    renderWithApp(<SearchPage />);

    const untimed = await screen.findByRole("link", { name: /公开页面.*时间未知/ });
    expect(untimed).toHaveAttribute("href", "/videos/BVuntimed");
    expect(screen.getByRole("link", { name: /片头.*00:00\.0/ })).toHaveAttribute("href", "/videos/BVzero?t=0");
    const withoutSource = screen.getByText("旧版无来源结果").closest("article");
    expect(withoutSource).toHaveTextContent("无来源");
    expect(withoutSource).not.toHaveTextContent(/00:00\.0|时间未知/);
  });

  it("shows empty state for a query with no results", async () => {
    const user = userEvent.setup();
    renderWithApp(<SearchPage />);
    await user.type(screen.getByLabelText("搜索知识原子"), "不存在的词xyz{Enter}");
    await waitFor(() => {
      expect(screen.getByText(/的匹配结果/)).toBeInTheDocument();
    });
  });

  it("does not commit the query while an IME composition is active", async () => {
    const user = userEvent.setup();
    const searched: string[] = [];
    server.use(http.get("/api/search", ({ request }) => {
      searched.push(new URL(request.url).searchParams.get("q") ?? "");
      return HttpResponse.json({ results: [], total: 0, has_more: false });
    }));
    renderWithApp(<SearchPage />);
    const input = screen.getByLabelText("搜索知识原子") as HTMLInputElement;
    // CompositionEvent defaults to bubbles:false — React would never see it
    fireEvent.compositionStart(input);
    await user.type(input, "防水");
    // composition still active: even past the debounce window nothing searches
    await new Promise((r) => setTimeout(r, 600));
    expect(input.value).toBe("防水");
    expect(searched).toEqual([""]);
    // ending the composition lets the debounced commit run
    input.value = "防水";
    fireEvent.compositionEnd(input);
    await waitFor(() => {
      expect(searched).toEqual(["", "防水"]);
    });
  });

  it("never lets a slow stale response overwrite a newer query's results", async () => {
    const user = userEvent.setup();
    server.use(
      http.get("/api/search", async ({ request }) => {
        const q = new URL(request.url).searchParams.get("q") ?? "";
        if (q === "慢查询") {
          await new Promise((r) => setTimeout(r, 900));
          return HttpResponse.json({
            results: [{ id: "stale", claim: "这是过期慢响应的结果", category: null,
                        space: null, polarity: "recommend", status: "candidate",
                        conditions: {}, parameters: [], prices: [],
                        video: "BVslow", video_title: "慢", ms: 0, mod: "ASR",
                        evidence_text: "" }],
          });
        }
        return HttpResponse.json({
          results: [{ id: "fresh", claim: "这是新查询的结果", category: null,
                      space: null, polarity: "recommend", status: "candidate",
                      conditions: {}, parameters: [], prices: [],
                      video: "BVfresh", video_title: "快", ms: 0, mod: "ASR",
                      evidence_text: "" }],
        });
      }),
    );
    renderWithApp(<SearchPage />);

    const box = screen.getByLabelText("搜索知识原子");
    await user.type(box, "慢查询");
    await waitFor(() => expect(screen.getByText(/这是过期慢响应的结果/)).toBeInTheDocument(),
                  { timeout: 2500 });
    await user.clear(box);
    await user.type(box, "新查询");
    // the claim contains the query token -> Highlight splits it across
    // <mark> elements, so assert on body text rather than one node
    await waitFor(() => expect(document.body.textContent).toContain("这是新查询的结果"),
                  { timeout: 2500 });
    // let the stale response land late - it must not clobber the newer one
    await new Promise((r) => setTimeout(r, 1100));
    expect(screen.queryByText(/这是过期慢响应的结果/)).not.toBeInTheDocument();
    expect(document.body.textContent).toContain("这是新查询的结果");
  });
});
