import { beforeEach, expect, it } from "vitest";
import { screen } from "@testing-library/react";
import { http, HttpResponse } from "msw";
import { server } from "@/test/server";
import { renderWithApp } from "@/test/utils";
import { installPersonalFixtures, projectFixture } from "@/features/project/test-fixtures";
import type { Checklist } from "@/lib/personal-api";
import ChecksPage from "./checks-page";

const base = {
  project_id: projectFixture.project_id, space: "卫生间", stage: "泥瓦", revision: 1,
  state: "active" as const, items: [], created_at: "2026-12-01T00:00:00Z", updated_at: "2026-12-01T00:00:00Z",
};
const active: Checklist = { ...base, instance_id: "active-list", title: "正在核对", lifecycle_state: "active", progress: { total: 3, complete: 1 } };
const archived: Checklist = { ...base, instance_id: "archived-list", title: "归档清单", lifecycle_state: "archived", progress: { total: 2, complete: 2 } };

beforeEach(() => {
  installPersonalFixtures();
  server.use(http.get(`/api/projects/${projectFixture.project_id}/checklists`, () => HttpResponse.json({
    checklists: [active, archived], total: 2, offset: 0, limit: 30,
  })));
});

it("links an active checklist straight to the capture entry and omits it for archived lists", async () => {
  renderWithApp(<ChecksPage />);
  const capture = await screen.findByRole("link", { name: /拍照记录/ });
  expect(capture).toHaveAttribute("href", `/checks/${active.instance_id}?capture=1`);
  expect(screen.getAllByRole("link", { name: /拍照记录/ })).toHaveLength(1);
  expect(screen.getByRole("link", { name: /归档清单/ })).toHaveAttribute("href", `/checks/${archived.instance_id}`);
});
