import type { Account, AllocationSlice, MergedHoldings, Person } from "@fireplan/api-client";

import { drawable, formatShare, sliceColor, sliceLabel, PALETTE } from "../allocation";
import { holdingRows } from "../HoldingsCard";

const people = [{ id: "p1", name: "Alex Example" }] as Person[];
const accounts = [
  { id: "a1", name: "ISA", provider: { id: "pr1", name: "Example Broker" } },
  { id: "a2", name: "GIA", provider: null },
] as unknown as Account[];
const ctx = { people, accounts };

describe("allocation labels", () => {
  it("names slices for every grouping", () => {
    expect(sliceLabel("asset_class", "uk_equity", ctx)).toBe("UK equity");
    expect(sliceLabel("asset_class", "unclassified", ctx)).toBe("Not broken down");
    expect(sliceLabel("wrapper", "workplace_dc", ctx)).toBe("Workplace pension");
    expect(sliceLabel("owner", "p1", ctx)).toBe("Alex Example");
    expect(sliceLabel("owner", "joint", ctx)).toBe("Joint");
    expect(sliceLabel("owner", "gone", ctx)).toBe("Unknown");
    expect(sliceLabel("owner", "p1", { ...ctx, people: undefined })).toBe("…");
    expect(sliceLabel("provider", "pr1", ctx)).toBe("Example Broker");
    expect(sliceLabel("provider", "none", ctx)).toBe("No provider");
    expect(sliceLabel("currency", "USD", ctx)).toBe("USD");
  });

  it("formats shares as percentages", () => {
    expect(formatShare("0.641026")).toBe("64.1%");
    expect(formatShare("1")).toBe("100.0%");
    expect(formatShare(null)).toBe("—");
  });

  it("draws only positive slices", () => {
    const slices = [
      { key: "a", value_base: "100", share: "1.1" },
      { key: "b", value_base: "0", share: "0" },
      { key: "c", value_base: "-10", share: "-0.1" },
    ] as AllocationSlice[];
    expect(drawable(slices).map((s) => s.key)).toEqual(["a"]);
  });

  it("cycles colours", () => {
    expect(sliceColor(0)).toBe(PALETTE[0]);
    expect(sliceColor(PALETTE.length)).toBe(PALETTE[0]);
  });
});

describe("holding rows", () => {
  it("lists instruments, then cash, then manual accounts", () => {
    const data = {
      holdings: [{ instrument_id: "i1" }],
      cash: [{ currency: "GBP" }, { currency: "USD" }],
      manual: [{ account_id: "m1" }],
    } as unknown as MergedHoldings;
    expect(holdingRows(data).map((r) => r.key)).toEqual(["i-i1", "c-GBP", "c-USD", "m-m1"]);
  });
});
