import { Text, View } from "react-native";

import { cn } from "@/lib/cn";

export interface StatProps {
  label: string;
  value: string;
  hint?: string;
  className?: string;
}

export function Stat({ label, value, hint, className }: StatProps) {
  return (
    <View className={cn("gap-1", className)}>
      <Text className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</Text>
      <Text className="text-2xl font-semibold text-slate-900">{value}</Text>
      {hint ? <Text className="text-sm text-slate-500">{hint}</Text> : null}
    </View>
  );
}
