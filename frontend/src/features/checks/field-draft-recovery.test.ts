import { afterEach, beforeEach, expect, it, vi } from "vitest";
import {
  discardFieldDraftBackup, fieldOperationConfirmed, listFieldDraftBackups, markFieldOperationConfirmed,
  readFieldDraftBackup, writeFieldDraftBackup,
} from "./field-draft-recovery";

const scope = '["origin","library","item","owner"]';
const otherScope = `${scope}:other`;
const operation = "abcdefab-1234-4abc-8abc-abcdefabcdef";
const day = 24 * 60 * 60 * 1000;
const raw = (note: string, time = Date.now()) => JSON.stringify({ updated_at: time, draft: { note } });

beforeEach(() => localStorage.clear());
afterEach(() => vi.restoreAllMocks());

it("keeps independent tab successors when a shared predecessor is replaced and discarded", () => {
  const first = writeFieldDraftBackup(scope, raw("original"));
  const other = writeFieldDraftBackup(otherScope, raw("another owner"));
  const left = writeFieldDraftBackup(scope, raw("left tab"), first);
  const rightRaw = raw("right tab");
  const right = writeFieldDraftBackup(scope, rightRaw, first);

  expect(readFieldDraftBackup(scope, first)).toBeNull();
  expect(readFieldDraftBackup(scope, other)).toBeNull();
  expect(listFieldDraftBackups(scope).map(({ id }) => id)).toEqual(expect.arrayContaining([left, right]));

  discardFieldDraftBackup(scope, left);
  expect(listFieldDraftBackups(scope)).toEqual([{ id: right, raw: rightRaw }]);
  expect(listFieldDraftBackups(otherScope).map(({ id }) => id)).toEqual([other]);
});

it("keeps the old snapshot when a replacement fails and reports success after a failed cleanup", () => {
  const firstRaw = raw("original");
  const first = writeFieldDraftBackup(scope, firstRaw);
  const quota = new DOMException("Storage full", "QuotaExceededError");
  const setItem = vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw quota; });
  let failure: unknown;
  try { writeFieldDraftBackup(scope, raw("failed"), first); } catch (error) { failure = error; }
  expect(failure).toBe(quota);
  expect(readFieldDraftBackup(scope, first)).toBe(firstRaw);
  setItem.mockRestore();

  vi.spyOn(Storage.prototype, "removeItem").mockImplementation(() => { throw new Error("cleanup unavailable"); });
  const nextRaw = raw("saved");
  const next = writeFieldDraftBackup(scope, nextRaw, first);
  expect(readFieldDraftBackup(scope, next)).toBe(nextRaw);
});

it("filters stale, future and malformed snapshots and bounds Unicode storage by encoded bytes", () => {
  const clock = vi.spyOn(Date, "now").mockReturnValue(2 * day);
  const expired = writeFieldDraftBackup(scope, raw("expired"));
  clock.mockReturnValue(3 * day + 1);
  const future = writeFieldDraftBackup(scope, raw("not yet valid"));
  clock.mockReturnValue(3 * day);
  const currentRaw = raw("current");
  const current = writeFieldDraftBackup(scope, currentRaw);

  expect(readFieldDraftBackup(scope, expired)).toBeNull();
  expect(readFieldDraftBackup(scope, future)).toBeNull();
  expect(listFieldDraftBackups(scope)).toEqual([{ id: current, raw: currentRaw }]);
  expect(() => writeFieldDraftBackup(scope, "{")).toThrow(TypeError);
  expect(() => writeFieldDraftBackup(scope, raw("现".repeat(180_000)))).toThrow(TypeError);

  clock.mockReturnValue(3 * day + 1);
  expect(listFieldDraftBackups(scope).map(({ id }) => id)).toEqual([future, current]);
});

it("scopes confirmation to an operation and expires an old marker separately from a newer confirmation", () => {
  const clock = vi.spyOn(Date, "now").mockReturnValue(2 * day);
  markFieldOperationConfirmed(scope, operation.toUpperCase());
  expect(fieldOperationConfirmed(scope, operation)).toBe(true);
  expect(fieldOperationConfirmed(otherScope, operation)).toBe(false);
  expect(fieldOperationConfirmed(scope, "not-an-operation")).toBe(false);

  clock.mockReturnValue(2 * day + 1);
  markFieldOperationConfirmed(scope, operation);
  clock.mockReturnValue(3 * day);
  expect(fieldOperationConfirmed(scope, operation)).toBe(true);
  clock.mockReturnValue(3 * day + 1);
  expect(fieldOperationConfirmed(scope, operation)).toBe(false);
});
