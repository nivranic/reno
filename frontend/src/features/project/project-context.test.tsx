import { beforeEach, describe, expect, it } from "vitest";
import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { http, HttpResponse } from "msw";
import { server } from "@/test/server";
import { renderWithApp } from "@/test/utils";
import { makeAsk } from "@/mocks/fixtures";
import { resetReadingSessions } from "@/lib/reading-session";
import AskPage from "@/features/ask/ask-page";
import { installPersonalFixtures, projectFixture } from "./test-fixtures";

beforeEach(() => { resetReadingSessions(); installPersonalFixtures(); });
describe("explicit project conditions", () => {
  it.each(["granted", "denied", "failed"])("waits for the initial condition editor scope (%s)", async (outcome) => {
    const user = userEvent.setup();
    let confirmAccess!: () => void;
    let finishProject!: () => void;
    let projectReadStarted = false;
    const pendingAccess = new Promise<void>((resolve) => { confirmAccess = resolve; });
    const pendingProject = new Promise<void>((resolve) => { finishProject = resolve; });
    server.use(
      http.get("/api/capabilities", async () => {
        await pendingAccess;
        if (outcome === "failed") return HttpResponse.json({}, { status: 503 });
        return HttpResponse.json({ library_id: "personal-test", primary_epoch: 1, personal_read: outcome === "granted" });
      }),
      http.get("/api/projects/default", async () => {
        projectReadStarted = true;
        await pendingProject;
        return HttpResponse.json({ enabled: true, project: projectFixture });
      }),
    );
    try {
      renderWithApp(<AskPage />);
      const adjust = () => screen.getByRole("button", { name: "调整本次条件" });
      expect(adjust()).toBeDisabled();
      confirmAccess();
      if (outcome === "granted") {
        await waitFor(() => expect(projectReadStarted).toBe(true));
        expect(adjust()).toBeDisabled();
        finishProject();
      }
      await waitFor(() => expect(adjust()).toBeEnabled());
      await user.click(adjust());
      await user.type(screen.getByLabelText("条件空间"), "阳台");
      await user.click(screen.getByRole("button", { name: "仅用于本次" }));
      expect(screen.getByText("本次使用：空间：阳台")).toBeInTheDocument();
    } finally {
      confirmAccess();
      finishProject();
    }
  });

  it("allows an empty profile and keeps one-request changes separate from the project and old answers", async () => {
    const user = userEvent.setup(); const writes: unknown[] = []; const asks: Record<string, unknown>[] = [];
    server.use(http.patch("/api/projects/:id", async ({ request }) => { writes.push(await request.json()); return HttpResponse.json({}); }), http.post("/api/ask", async ({ request }) => { asks.push(await request.json() as Record<string, unknown>); return HttpResponse.json(makeAsk("防水")); }));
    renderWithApp(<AskPage />);
    await user.click(await screen.findByRole("button", { name: "使用项目条件" }));
    await user.type(screen.getByLabelText("问题输入框"), "防水{Enter}");
    await screen.findByText(/主流做法如下/);
    expect(asks[0].context_snapshot).toEqual({ 空间: "卫生间", 基层: "水泥" });
    await user.click(screen.getByRole("button", { name: "调整本次条件" }));
    await user.clear(screen.getByLabelText("条件空间")); await user.type(screen.getByLabelText("条件空间"), "厨房");
    await user.click(screen.getByRole("button", { name: "仅用于本次" }));
    expect(screen.getByText(/本次使用：空间：厨房/)).toBeInTheDocument();
    expect(screen.getByText(/本回答使用：空间：卫生间.*旧回答未重算/)).toBeInTheDocument();
    expect(writes).toHaveLength(0); expect(asks).toHaveLength(1);
  });
  it("only persists project conditions after the explicit save action", async () => {
    const user = userEvent.setup(); const writes: { changes: { profile: { conditions: Record<string, string> } }; base_revision: number }[] = [];
    server.use(http.patch("/api/projects/:id", async ({ request }) => { const body = await request.json() as typeof writes[number]; writes.push(body); return HttpResponse.json({ project: { ...projectFixture, profile: body.changes.profile, revision: 2 }, operation_id: "op" }); }));
    renderWithApp(<AskPage />);
    await screen.findByRole("button", { name: "使用项目条件" });
    await user.click(screen.getByRole("button", { name: "调整本次条件" }));
    await user.type(screen.getByLabelText("条件空间"), "阳台");
    await user.click(screen.getByRole("button", { name: "保存为项目条件并用于本次" }));
    await waitFor(() => expect(writes).toHaveLength(1));
    expect(writes[0].base_revision).toBe(1);
    expect(writes[0].changes.profile.conditions).toEqual({ 空间: "阳台" });
    await waitFor(() => expect(screen.getByText(/本次使用：空间：阳台/)).toBeInTheDocument());
  });
});
