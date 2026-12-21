import { useId } from "react";
import { Text, View } from "react-native";

import { cn } from "@/lib/cn";

import type { SliderProps } from "./Slider";

/** Web: a native range input. Moving it reports drafts; releasing it (pointer or key) is final. */
export function Slider({ label, value, min, max, step, format, onChange, disabled = false, className }: SliderProps) {
  const id = useId();
  const commit = (target: EventTarget) => onChange(Number((target as HTMLInputElement).value), true);
  return (
    <View className={cn("gap-1.5", className)}>
      <View className="flex-row items-baseline justify-between gap-3">
        <label htmlFor={id}>
          <Text className="text-sm font-medium text-slate-700">{label}</Text>
        </label>
        <Text className="text-base font-semibold text-slate-900">{format(value)}</Text>
      </View>
      <input
        id={id}
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        disabled={disabled}
        aria-valuetext={format(value)}
        onChange={(event) => onChange(Number(event.target.value), false)}
        onPointerUp={(event) => commit(event.currentTarget)}
        onKeyUp={(event) => commit(event.currentTarget)}
        onTouchEnd={(event) => commit(event.currentTarget)}
        style={{ width: "100%", accentColor: "#0f766e", minHeight: 32 }}
      />
    </View>
  );
}
