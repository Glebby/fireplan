import {
  MAX_IMPORT_FILE_BYTES,
  MAX_IMPORT_FILES,
  uploadProblem,
} from "../limits";

function fakeFile(name: string, size = 100): { name: string; blob: Blob } {
  return { name, blob: new Blob(["x".repeat(size)]) };
}

function bigFile(name: string): { name: string; blob: Blob } {
  return { name, blob: { size: MAX_IMPORT_FILE_BYTES + 1 } as unknown as Blob };
}

describe("uploadProblem", () => {
  it("returns null for files within limits", () => {
    expect(uploadProblem([fakeFile("a.csv")])).toBeNull();
  });

  it("rejects more than MAX_IMPORT_FILES", () => {
    const files = Array.from({ length: MAX_IMPORT_FILES + 1 }, (_, i) => fakeFile(`${i}.csv`));
    expect(uploadProblem(files)).toMatch(/at most 20 files/);
  });

  it("accounts for existing files in a batch", () => {
    const files = [fakeFile("a.csv"), fakeFile("b.csv")];
    expect(uploadProblem(files, MAX_IMPORT_FILES - 1)).toMatch(/add at most 1/);
  });

  it("rejects oversized files by name", () => {
    const files = [fakeFile("ok.csv"), bigFile("huge.csv")];
    expect(uploadProblem(files)).toMatch(/huge\.csv/);
  });

  it("lists all oversized files", () => {
    const result = uploadProblem([bigFile("a.csv"), bigFile("b.csv")]);
    expect(result).toMatch(/a\.csv/);
    expect(result).toMatch(/b\.csv/);
  });

  it("checks count before size", () => {
    const files = Array.from({ length: MAX_IMPORT_FILES + 1 }, (_, i) => bigFile(`${i}.csv`));
    expect(uploadProblem(files)).toMatch(/at most 20 files/);
  });

  it("returns null at the exact file count limit", () => {
    const files = Array.from({ length: MAX_IMPORT_FILES }, (_, i) => fakeFile(`${i}.csv`));
    expect(uploadProblem(files)).toBeNull();
  });

  it("returns null at the exact size limit", () => {
    const file = { name: "exact.csv", blob: { size: MAX_IMPORT_FILE_BYTES } as unknown as Blob };
    expect(uploadProblem([file])).toBeNull();
  });
});
