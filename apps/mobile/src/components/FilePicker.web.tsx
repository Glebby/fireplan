import { useId, useRef } from "react";
import { Text, View } from "react-native";

import { Button } from "./Button";
import type { FilePickerProps } from "./FilePicker";

export type { FilePickerProps, PickedFile } from "./FilePicker";

/** Web: a hidden <input type="file"> behind a button. */
export function FilePicker({ label, accept, files, onPick, multiple = false, hint }: FilePickerProps) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  const chosen =
    files.length === 0 ? (multiple ? "No files chosen" : "No file chosen") : files.map((f) => f.name).join(", ");
  return (
    <View className="gap-1.5">
      <Text className="text-sm font-medium text-slate-700">{label}</Text>
      <input
        id={id}
        ref={input}
        type="file"
        accept={accept}
        multiple={multiple}
        style={{ display: "none" }}
        onChange={(event) => {
          const picked = Array.from(event.target.files ?? []);
          onPick(picked.map((f) => ({ name: f.name, blob: f })));
          event.target.value = "";
        }}
      />
      <View className="flex-row flex-wrap items-center gap-3">
        <Button
          title={files.length ? (multiple ? "Choose other files" : "Choose another file") : multiple ? "Choose files" : "Choose file"}
          variant="secondary"
          onPress={() => input.current?.click()}
        />
        <Text className="flex-1 text-sm text-slate-700" numberOfLines={2}>
          {chosen}
        </Text>
      </View>
      {hint ? <Text className="text-sm text-slate-500">{hint}</Text> : null}
    </View>
  );
}
