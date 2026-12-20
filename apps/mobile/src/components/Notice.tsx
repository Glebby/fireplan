import { Text, View } from "react-native";

import { cn } from "@/lib/cn";

type Tone = "info" | "success" | "warning" | "error";

const tones: Record<Tone, { box: string; text: string }> = {
  info: { box: "bg-sky-50 border-sky-200", text: "text-sky-900" },
  success: { box: "bg-emerald-50 border-emerald-200", text: "text-emerald-900" },
  warning: { box: "bg-amber-50 border-amber-200", text: "text-amber-900" },
  error: { box: "bg-red-50 border-red-200", text: "text-red-800" },
};

export interface NoticeProps {
  message: string;
  title?: string;
  tone?: Tone;
  className?: string;
}

/** An inline banner for errors, hints and confirmations. */
export function Notice({ message, title, tone = "info", className }: NoticeProps) {
  return (
    <View
      accessibilityRole={tone === "error" ? "alert" : undefined}
      className={cn("rounded-lg border px-4 py-3", tones[tone].box, className)}
    >
      {title ? <Text className={cn("mb-1 font-semibold", tones[tone].text)}>{title}</Text> : null}
      <Text className={cn("text-sm leading-5", tones[tone].text)}>{message}</Text>
    </View>
  );
}
