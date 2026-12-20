import { useId } from "react";
import { Text, View } from "react-native";

import { cn } from "@/lib/cn";

import type { DateFieldProps } from "./DateField";

/** Web: the browser's native date picker. Its value is always YYYY-MM-DD (or "" if incomplete). */
export function DateField({ label, value, onChange, max, error, hint, className }: DateFieldProps) {
  const id = useId();
  return (
    <View className={cn("gap-1.5", className)}>
      <label htmlFor={id}>
        <Text className="text-sm font-medium text-slate-700">{label}</Text>
      </label>
      <input
        id={id}
        type="date"
        value={value}
        max={max}
        min="1900-01-01"
        placeholder="YYYY-MM-DD"
        aria-invalid={error ? true : undefined}
        onChange={(event) => onChange(event.target.value)}
        className={cn(
          "rounded-lg border bg-white px-3 py-2 text-base text-slate-900 outline-none",
          error ? "border-red-400" : "border-slate-300 focus:border-brand-600",
        )}
        style={{ fontFamily: "inherit", minHeight: 44 }}
      />
      {error ? (
        <Text className="text-sm text-red-600">{error}</Text>
      ) : hint ? (
        <Text className="text-sm text-slate-500">{hint}</Text>
      ) : null}
    </View>
  );
}
