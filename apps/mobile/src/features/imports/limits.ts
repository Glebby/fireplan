import type { PickedFile } from "@/components";

/** The API's limits (`MAX_FILES`, `importing.MAX_BYTES`): checked here first for a clear message,
 * since an oversized request is cut off before the API can explain. */
export const MAX_IMPORT_FILES = 20;
export const MAX_IMPORT_FILE_BYTES = 5 * 1024 * 1024;

/** Why these files can't be uploaded (to a batch that already has `existing` files), or null. */
export function uploadProblem(files: PickedFile[], existing = 0): string | null {
  if (files.length + existing > MAX_IMPORT_FILES) {
    return existing
      ? `An import has at most ${MAX_IMPORT_FILES} files: this one has ${existing}, so add at most ${Math.max(MAX_IMPORT_FILES - existing, 0)}.`
      : `Choose at most ${MAX_IMPORT_FILES} files at a time.`;
  }
  const big = files.filter((f) => f.blob.size > MAX_IMPORT_FILE_BYTES).map((f) => f.name);
  if (big.length) return `Files must be 5 MB or smaller: ${big.join(", ")}.`;
  return null;
}
