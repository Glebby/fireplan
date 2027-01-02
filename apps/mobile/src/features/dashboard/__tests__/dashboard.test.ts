import type { Account } from "@fireplan/api-client";

import {
  EMPTY_SELECTION,
  JOINT,
  NO_PROVIDER,
  isEmptySelection,
  selectedAccounts,
  selectionIds,
  toggle,
} from "../selection";
import { axisBounds, axisSections, compactAmount, formatRate, rangeStart, thin } from "../series";

function account(overrides: Partial<Account>): Account {
  return {
    id: "a",
    name: "Account",
    kind: "ledger",
    wrapper: "isa",
    currency: "GBP",
    owner_person_id: null,
    provider: null,
    tags: [],
    include_in_planner: true,
    broker_account_id: null,
    created_at: "2026-01-01T00:00:00Z",
    ...overrides,
  } as Account;
}

const accounts = [
  account({ id: "1", owner_person_id: "alex", wrapper: "isa", provider: { id: "p1", name: "Broker" } as never }),
  account({ id: "2", owner_person_id: "alex", wrapper: "sipp", tags: [{ id: "t1", name: "Long term" } as never] }),
  account({ id: "3", owner_person_id: "sam", wrapper: "isa", tags: [{ id: "t1", name: "Long term" } as never] }),
  account({ id: "4", owner_person_id: null, wrapper: "cash" }),
];

describe("selection", () => {
  it("selects everything when empty", () => {
    expect(isEmptySelection(EMPTY_SELECTION)).toBe(true);
    expect(selectionIds(accounts, EMPTY_SELECTION)).toBeUndefined();
    expect(selectedAccounts(accounts, EMPTY_SELECTION)).toHaveLength(4);
  });

  it("ORs within a grouping and ANDs across groupings", () => {
    let s = toggle(EMPTY_SELECTION, "wrappers", "isa");
    s = toggle(s, "wrappers", "sipp");
    expect(selectionIds(accounts, s)).toEqual(["1", "2", "3"]);
    s = toggle(s, "owners", "alex");
    expect(selectionIds(accounts, s)).toEqual(["1", "2"]);
    s = toggle(s, "tags", "t1");
    expect(selectionIds(accounts, s)).toEqual(["2"]);
  });

  it("matches joint accounts and accounts without a provider", () => {
    expect(selectionIds(accounts, toggle(EMPTY_SELECTION, "owners", JOINT))).toEqual(["4"]);
    expect(selectionIds(accounts, toggle(EMPTY_SELECTION, "providers", NO_PROVIDER))).toEqual(["2", "3", "4"]);
  });

  it("returns an empty list, not undefined, when nothing matches", () => {
    let s = toggle(EMPTY_SELECTION, "owners", "sam");
    s = toggle(s, "wrappers", "cash");
    expect(selectionIds(accounts, s)).toEqual([]);
  });

  it("toggles a choice off again", () => {
    const on = toggle(EMPTY_SELECTION, "accounts", "3");
    expect(isEmptySelection(toggle(on, "accounts", "3"))).toBe(true);
  });
});

describe("series helpers", () => {
  it("computes chart range starts", () => {
    expect(rangeStart("all", "2027-01-02")).toBeUndefined();
    expect(rangeStart("ytd", "2027-01-02")).toBe("2027-01-01");
    expect(rangeStart("1y", "2027-01-02")).toBe("2026-01-02");
    expect(rangeStart("5y", "2028-02-29")).toBe("2023-02-28");
  });

  it("thins points but keeps the first and last", () => {
    const points = Array.from({ length: 1000 }, (_, i) => i);
    const out = thin(points, 100);
    expect(out).toHaveLength(100);
    expect(out[0]).toBe(0);
    expect(out.at(-1)).toBe(999);
    expect(thin([1, 2, 3], 100)).toEqual([1, 2, 3]);
  });

  it("formats rates from decimal strings", () => {
    expect(formatRate("0.054321")).toBe("+5.4%");
    expect(formatRate("-0.1")).toBe("-10.0%");
    expect(formatRate("0")).toBe("0.0%");
    expect(formatRate("-0.00001")).toBe("0.0%");
    expect(formatRate(null)).toBe("—");
    expect(formatRate("1.5", 0)).toBe("+150%");
  });

  it("fits a round y axis around the data", () => {
    const high = axisBounds([760_000, 951_000]);
    expect(high.offset).toBeGreaterThanOrEqual(500_000);
    expect(high.offset).toBeLessThanOrEqual(760_000);
    expect(high.offset + high.span).toBeGreaterThanOrEqual(951_000);
    expect(axisBounds([800, 1_000])).toEqual({ offset: 800, span: 200 });
    // Close to zero: start at zero.
    expect(axisBounds([10, 1_000])).toEqual({ offset: 0, span: 1_000 });
    // Negative values (a withdrawn account's contributions) are included.
    const mixed = axisBounds([-500, 2_000]);
    expect(mixed.offset).toBeLessThanOrEqual(-500);
    expect(mixed.offset + mixed.span).toBeGreaterThanOrEqual(2_000);
    expect(axisBounds([])).toEqual({ offset: 0, span: 1 });
    expect(axisBounds([0, 0])).toEqual({ offset: 0, span: 1 });
    const flat = axisBounds([5_000, 5_000]);
    expect(flat.offset).toBeLessThanOrEqual(5_000);
    expect(flat.offset + flat.span).toBeGreaterThanOrEqual(5_000);
  });

  it("splits an axis that crosses zero into round sections above and below", () => {
    const axis = axisBounds([-500, 2_000]);
    const { step, above, below } = axisSections(axis);
    expect(above + below).toBe(4);
    expect(below).toBeGreaterThan(0);
    expect(-below * step).toBeCloseTo(axis.offset);
    expect(above * step).toBeGreaterThanOrEqual(2_000);
    expect(axisSections({ offset: 800, span: 200 })).toEqual({ step: 50, above: 4, below: 0 });
    // Data that tops out at zero still gets a section above the axis.
    for (const data of [[0, -1_000], [-1_000, -1_000], [-250, -1_000]]) {
      const s = axisSections(axisBounds(data));
      expect(s.above).toBeGreaterThanOrEqual(1);
      expect(s.above + s.below).toBe(4);
    }
  });

  it("formats compact axis amounts", () => {
    expect(compactAmount(1_234_567, "£")).toBe("£1.2m");
    expect(compactAmount(45_000, "£")).toBe("£45k");
    expect(compactAmount(1_500)).toBe("1.5k");
    expect(compactAmount(-250, "£")).toBe("-£250");
  });
});
