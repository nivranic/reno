import { describe, expect, it } from "vitest";
import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { renderWithApp } from "@/test/utils";
import { makeEvents } from "@/mocks/fixtures";
import { AtomPanel } from "./atom-panel";
import { createWorkbenchStore, WorkbenchStoreProvider } from "./workbench-store";

describe("workbench relation hints", () => {
  it("shows outdated relations separately from an active conflict and keeps original evidence", () => {
    const atom = makeEvents("BVmock000").atoms[0];
    atom.has_conflict = false;
    atom.has_outdated_conflict = true;
    renderWithApp(<WorkbenchStoreProvider store={createWorkbenchStore("BVmock000")}><AtomPanel atoms={[atom]} /></WorkbenchStoreProvider>);
    expect(screen.getByText(/旧关联待更新/)).toBeInTheDocument();
    expect(screen.queryByText(/存在来源分歧，人工确认不消除冲突/)).not.toBeInTheDocument();
    expect(screen.getByText(atom.claim)).toBeInTheDocument();
  });

  it("selects untimed evidence without seeking and seeks when its time is zero", async () => {
    const atom = makeEvents("BVmock000").atoms[0];
    const evidence = atom.evidence[0];
    atom.evidence = [
      { ...evidence, id: "published", ms: null, end: null, mod: "published_text_summary" },
      { ...evidence, id: "start", ms: 0, end: 1000 },
    ];
    const store = createWorkbenchStore("BVmock000");
    renderWithApp(<WorkbenchStoreProvider store={store}><AtomPanel atoms={[atom]} /></WorkbenchStoreProvider>);
    const user = userEvent.setup();

    await user.click(screen.getByText(atom.claim));
    expect(store.getState()).toMatchObject({ selectedAtomId: atom.id, selectedEvId: "published", requestedMs: null });
    await user.click(screen.getByRole("button", { name: /时间未知/ }));
    expect(store.getState().requestedMs).toBeNull();
    await user.click(screen.getByRole("button", { name: /00:00\.0/ }));
    expect(store.getState()).toMatchObject({ selectedAtomId: atom.id, selectedEvId: "start", requestedMs: 0 });
  });
});
