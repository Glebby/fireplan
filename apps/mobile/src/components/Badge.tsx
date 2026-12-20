import { Text, View } from "react-native";

import { cn } from "@/lib/cn";

type Tone = "neutral" | "brand" | "success" | "warning" | "danger";

const tones: Record<Tone, { box: string; text: string }> = {
  neutral: { box: "bg-slate-100 border-slate-200", text: "text-slate-700" },
  brand: { box: "bg-brand-50 border-brand-200", text: "text-brand-800" },
  success: { box: "bg-emerald-50 border-emerald-200", text: "text-emerald-800" },
  warning: { box: "bg-amber-50 border-amber-200", text: "text-amber-800" },
  danger: { box: "bg-red-50 border-red-200", text: "text-red-700" },
};

export function Badge({ label, tone = "neutral" }: { label: string; tone?: Tone }) {
  return (
    <View className={cn("self-start rounded-full border px-2 py-0.5", tones[tone].box)}>
      <Text className={cn("text-xs font-medium", tones[tone].text)}>{label}</Text>
    </View>
  );
}
