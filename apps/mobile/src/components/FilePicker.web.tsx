import { useId, useRef } from "react";
import { Text, View } from "react-native";

import { Button } from "./Button";
import type { FilePickerProps } from "./FilePicker";

export type { FilePickerProps, PickedFile } from "./FilePicker";

/** Web: a hidden <input type="file"> behind a button. */
export function FilePicker({ label, accept, file, onPick, hint }: FilePickerProps) {
  const id = useId();
  const input = useRef<HTMLInputElement>(null);
  return (
    <View className="gap-1.5">
      <Text className="text-sm font-medium text-slate-700">{label}</Text>
      <input
        id={id}
        ref={input}
        type="file"
        accept={accept}
        style={{ display: "none" }}
        onChange={(event) => {
          const picked = event.target.files?.[0];
          onPick(picked ? { name: picked.name, blob: picked } : null);
          event.target.value = "";
        }}
      />
      <View className="flex-row flex-wrap items-center gap-3">
        <Button
          title={file ? "Choose another file" : "Choose file"}
          variant="secondary"
          onPress={() => input.current?.click()}
        />
        <Text className="text-sm text-slate-700" numberOfLines={1}>
          {file ? file.name : "No file chosen"}
        </Text>
      </View>
      {hint ? <Text className="text-sm text-slate-500">{hint}</Text> : null}
    </View>
  );
}
