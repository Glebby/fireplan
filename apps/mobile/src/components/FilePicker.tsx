import { Notice } from "./Notice";

export interface PickedFile {
  name: string;
  blob: Blob;
}

export interface FilePickerProps {
  label: string;
  accept?: string;
  file: PickedFile | null;
  onPick: (file: PickedFile | null) => void;
  hint?: string;
}

/** Native builds (v2) will use a document picker; for now uploads are web-only. */
export function FilePicker({ label }: FilePickerProps) {
  return <Notice message={`${label}: file uploads are available in the web app.`} />;
}
