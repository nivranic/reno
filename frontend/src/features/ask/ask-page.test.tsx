import { beforeEach, describe, expect, it } from "vitest";
import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import AskPage from "./ask-page";
import { renderWithApp } from "@/test/utils";
import { http } from "msw";
import { server } from "@/test/server";
import { makeAsk } from "@/mocks/fixtures";
import { resetReadingSessions } from "@/lib/reading-session";

beforeEach(() => resetReadingSessions());

describe("AskPage", () => {
  it("sends a question and renders the cited answer with evidence links", async () => {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    server.use(
      http.post("/api/ask", async ({ request }) => {
        bodies.push(await request.json());
        return Response.json(makeAsk("卫生间淋浴区防水要做多高？"));
      }),
    );
    renderWithApp(<AskPage />);

    const box = screen.getByLabelText("问题输入框");
    await user.type(box, "卫生间淋浴区防水要做多高？");
    await user.click(screen.getByRole("button", { name: "发送问题" }));

    await waitFor(() => {
      expect(bodies).toEqual([
        { question: "卫生间淋浴区防水要做多高？", history: [] },
      ]);
    });
    await waitFor(() => {
      expect(screen.getByText(/主流做法如下/)).toBeInTheDocument();
    });
    // conflict banner for the disputed topic
    expect(screen.getByText(/有分歧的主题/)).toBeInTheDocument();
    // citation chip deep-links into the workbench at the evidence timestamp;
    // tooltip carries the full video title (what gets truncated) plus claim
    const chip = screen.getByTitle(
      "卫生间防水施工全流程(mock)：卫生间淋浴区墙面防水应涂刷约1.8米高",
    );
    expect(chip.closest("a")).toHaveAttribute("href", "/videos/BVmock000?t=210000");
    // input cleared after send
    expect(box).toHaveValue("");
    // a normal-material answer carries no weak hint
    expect(screen.queryByText(/只有个别字面重合/)).not.toBeInTheDocument();
  });

  it("warns on a weak-material answer that did produce a model reply", async () => {
    const weak = { ...makeAsk("贷款利率是多少"), degraded: false, material_relevance: "weak" as const };
    server.use(http.post("/api/ask", () => Response.json(weak)));
    renderWithApp(<AskPage />);
    await userEvent.setup().type(screen.getByLabelText("问题输入框"), "贷款利率是多少{Enter}");

    expect(await screen.findByText(/只有个别字面重合，回答可能缺少直接依据/)).toBeInTheDocument();
    // the weak hint is not the degraded notice; both stay distinguishable
    expect(screen.queryByText(/本次为检索降级结果/)).not.toBeInTheDocument();
  });

  it("keeps unknown and missing citation times apart from a real start at zero", async () => {
    const response = makeAsk("防水");
    const ref = response.refs[0];
    const legacy = { ...ref, n: 2, video: "BVlegacy", video_title: "旧会话来源" };
    delete legacy.ms;
    response.answer = "三个引用 [1][2][3]。";
    response.refs = [
      { ...ref, video: "BVuntimed", video_title: "公开页面来源", ms: null },
      legacy,
      { ...ref, n: 3, video: "BVzero", video_title: "片头来源", ms: 0 },
    ];
    server.use(http.post("/api/ask", () => Response.json(response)));
    renderWithApp(<AskPage />);
    await userEvent.setup().type(screen.getByLabelText("问题输入框"), "防水{Enter}");

    const untimed = await screen.findByRole("link", { name: /公开页面来源.*时间未知/ });
    expect(untimed).toHaveAttribute("href", "/videos/BVuntimed");
    expect(screen.getByRole("link", { name: /旧会话来源.*时间未知/ })).toHaveAttribute("href", "/videos/BVlegacy");
    expect(screen.getByRole("link", { name: /片头来源.*00:00/ })).toHaveAttribute("href", "/videos/BVzero?t=0");
  });

  it("passes recent turns as history on a follow-up", async () => {
    const user = userEvent.setup();
    const bodies: unknown[] = [];
    server.use(
      http.post("/api/ask", async ({ request }) => {
        bodies.push(await request.json());
        return Response.json(makeAsk("追问"));
      }),
    );
    renderWithApp(<AskPage />);
    const box = screen.getByLabelText("问题输入框");

    await user.type(box, "防水要做多高？");
    await user.click(screen.getByRole("button", { name: "发送问题" }));
    await waitFor(() => expect(screen.getByText(/主流做法如下/)).toBeInTheDocument());

    await user.type(box, "那干区呢？");
    await user.click(screen.getByRole("button", { name: "发送问题" }));
    await waitFor(() => expect(bodies.length).toBe(2));
    const second = bodies[1] as { question: string; history: unknown[] };
    expect(second.question).toBe("那干区呢？");
    expect(second.history).toEqual([
      { role: "user", content: "防水要做多高？" },
      { role: "assistant", content: expect.stringContaining("主流做法") },
    ]);
  });

  it("retries the failed question without discarding an unrelated draft", async () => {
    const user = userEvent.setup();
    const question = "水电验收注意什么？";
    const draft = "地暖还需要核对什么？";
    const bodies: unknown[] = [];
    server.use(http.post("/api/ask", async ({ request }) => {
      bodies.push(await request.json());
      return bodies.length === 1
        ? new Response(null, { status: 500 })
        : Response.json(makeAsk(question));
    }));
    renderWithApp(<AskPage />);

    const box = screen.getByLabelText("问题输入框");
    await user.type(box, question);
    await user.click(screen.getByRole("button", { name: "发送问题" }));

    await screen.findByText(/HTTP 500/);
    expect(screen.getByText(question)).toBeInTheDocument();
    await user.type(box, draft);
    await user.click(screen.getByRole("button", { name: "重试" }));

    await screen.findByText(/主流做法如下/);
    expect(bodies).toEqual([{ question, history: [] }, { question, history: [] }]);
    expect(screen.getAllByText(question)).toHaveLength(1);
    expect(box).toHaveValue(draft);
  });

  it("keeps completed answers and an unsent draft when the route remounts", async () => {
    const user = userEvent.setup();
    let calls = 0;
    server.use(http.post("/api/ask", () => { calls++; return Response.json(makeAsk("防水")); }));
    const first = renderWithApp(<AskPage />);
    await user.type(screen.getByLabelText("问题输入框"), "防水{Enter}");
    await screen.findByText(/主流做法如下/);
    await user.type(screen.getByLabelText("问题输入框"), "尚未发送的补充条件");
    first.unmount();
    renderWithApp(<AskPage />);
    expect(screen.getByText(/主流做法如下/)).toBeInTheDocument();
    expect(screen.getByLabelText("问题输入框")).toHaveValue("尚未发送的补充条件");
    expect(calls).toBe(1);
  });

  it("clears a pending request and ignores its late response", async () => {
    const user = userEvent.setup();
    let resolve!: () => void;
    const pending = new Promise<void>((done) => { resolve = done; });
    server.use(http.post("/api/ask", async () => { await pending; return Response.json(makeAsk("防水")); }));
    renderWithApp(<AskPage />);
    await user.type(screen.getByLabelText("问题输入框"), "防水{Enter}");
    await screen.findByText(/正在检索知识库/);
    await user.click(screen.getByRole("button", { name: "清空会话" }));
    resolve();
    await waitFor(() => expect(screen.getByText("向装修知识库提问")).toBeInTheDocument());
    expect(screen.queryByText(/主流做法如下/)).not.toBeInTheDocument();
  });

  it("separates matching and old unbound relations while preserving saved answer text", async () => {
    let calls = 0;
    server.use(http.post("/api/ask", () => {
      calls++;
      const result = makeAsk("防水");
      result.conflicts.push({ cluster_id: "legacy", topic: "旧关联", conflict_id: null });
      return Response.json(result);
    }));
    const user = userEvent.setup();
    const first = renderWithApp(<AskPage />);
    await user.type(screen.getByLabelText("问题输入框"), "防水{Enter}");
    const matching = await screen.findByRole("region", { name: "依据匹配的分歧" });
    expect(matching).toHaveTextContent("回答生成时：1 个有分歧的主题");
    expect(matching).not.toHaveTextContent("旧关联");
    const history = screen.getByRole("region", { name: "历史关联待核对" });
    expect(within(history).getByText(/旧关联/)).toBeInTheDocument();
    expect(history).toHaveTextContent("判定依据未知");
    expect(screen.getByText(/主流做法如下/)).toBeInTheDocument();
    first.unmount();
    renderWithApp(<AskPage />);
    expect(screen.getByRole("region", { name: "历史关联待核对" })).toHaveTextContent("判定依据未知");
    expect(calls).toBe(1);
  });
});
