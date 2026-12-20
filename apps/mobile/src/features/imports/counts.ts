import type { ImportBatch, ImportRowStatus } from "@fireplan/api-client";

/** Rows with the given status (the API omits statuses with no rows). */
export function rowCount(batch: ImportBatch, status: ImportRowStatus): number {
  return batch.counts[status] ?? 0;
}
