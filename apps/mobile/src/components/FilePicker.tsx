import { Notice } from "./Notice";

export interface PickedFile {
  name: string;
  blob: Blob;
}

export interface FilePickerProps {
  label: string;
  accept?: string;
  /** The chosen files (one at most unless `multiple`). */
  files: PickedFile[];
  onPick: (files: PickedFile[]) => void;
  multiple?: boolean;
  hint?: string;
}

/** Native builds (v2) will use a document picker; for now uploads are web-only. */
export function FilePicker({ label }: FilePickerProps) {
  return <Notice message={`${label}: file uploads are available in the web app.`} />;
}
