import { importedMessage } from "../BackupSection";

describe("importedMessage", () => {
  it("counts what was imported", () => {
    expect(
      importedMessage({
        people: 1,
        accounts: 2,
        instruments: 1,
        transactions: 30,
        import_batches: 0,
        scenarios: 1,
        needs_credentials: [],
      }),
    ).toBe(
      "Imported 2 accounts, 30 transactions, 1 instrument, 1 person, 0 imports and 1 scenario. Values are being recalculated.",
    );
  });
});
