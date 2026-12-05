import { act, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { useImeEnterGuard } from "./use-ime-enter";

function Harness({ onEnter }: { onEnter: () => void }) {
  const ime = useImeEnterGuard<HTMLTextAreaElement>();
  return (
    <textarea
      aria-label="输入法测试框"
      {...ime.compositionHandlers}
      onKeyDown={(event) => {
        if (event.key === "Enter" && !event.shiftKey && !ime.isImeKey(event)) onEnter();
      }}
    />
  );
}

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

it("allows a plain Enter with no composition", () => {
  const onEnter = vi.fn();
  render(<Harness onEnter={onEnter} />);
  fireEvent.keyDown(screen.getByLabelText("输入法测试框"), { key: "Enter" });
  expect(onEnter).toHaveBeenCalledTimes(1);
});

it("blocks the Enter pressed while composition is active", () => {
  const onEnter = vi.fn();
  render(<Harness onEnter={onEnter} />);
  const input = screen.getByLabelText("输入法测试框");
  fireEvent.compositionStart(input);
  fireEvent.keyDown(input, { key: "Enter" });
  expect(onEnter).not.toHaveBeenCalled();
});

it("blocks the committing Enter that follows compositionend in the same task", () => {
  const onEnter = vi.fn();
  render(<Harness onEnter={onEnter} />);
  const input = screen.getByLabelText("输入法测试框");
  fireEvent.compositionStart(input);
  fireEvent.compositionEnd(input);
  fireEvent.keyDown(input, { key: "Enter" });
  expect(onEnter).not.toHaveBeenCalled();

  act(() => vi.advanceTimersByTime(31));
  fireEvent.keyDown(input, { key: "Enter" });
  expect(onEnter).toHaveBeenCalledTimes(1);
});

it("treats keyCode 229 as an IME key even without composition events", () => {
  const onEnter = vi.fn();
  render(<Harness onEnter={onEnter} />);
  fireEvent.keyDown(screen.getByLabelText("输入法测试框"), { key: "Enter", keyCode: 229 });
  expect(onEnter).not.toHaveBeenCalled();
});

it("does not leave the guard stuck when focus leaves mid-composition", () => {
  const onEnter = vi.fn();
  render(<Harness onEnter={onEnter} />);
  const input = screen.getByLabelText("输入法测试框");
  fireEvent.compositionStart(input);
  fireEvent.blur(input);
  fireEvent.keyDown(input, { key: "Enter" });
  expect(onEnter).toHaveBeenCalledTimes(1);
});
