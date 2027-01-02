import { Platform } from "react-native";

/** Saves `blob` as a file (web: a download). Native file saving comes with native builds (v2). */
export function downloadBlob(blob: Blob, filename: string): void {
  if (Platform.OS !== "web") throw new Error("Downloading files works on the web app only for now.");
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.appendChild(link);
  link.click();
  link.remove();
  // Give the browser a moment to start the download before the URL goes.
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
