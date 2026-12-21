import { Text, View } from "react-native";

import { cn } from "@/lib/cn";
import { clampStep } from "@/lib/planner";

import { Button } from "./Button";

export interface SliderProps {
  label: string;
  value: number;
  min: number;
  max: number;
  step: number;
  /** Step of the outer buttons on native (defaults to 10 steps). */
  bigStep?: number;
  format: (value: number) => string;
  /** `final` is false while the thumb is being dragged and true when it is released. */
  onChange: (value: number, final: boolean) => void;
  disabled?: boolean;
  className?: string;
}

/** Native fallback: a stepper (the web build uses a range input). Every press is final. */
export function Slider({
  label,
  value,
  min,
  max,
  step,
  bigStep,
  format,
  onChange,
  disabled = false,
  className,
}: SliderProps) {
  const big = bigStep ?? step * 10;
  const move = (delta: number) => onChange(clampStep(value + delta, min, max, step), true);
  return (
    <View className={cn("gap-1.5", className)}>
      <Text className="text-sm font-medium text-slate-700">{label}</Text>
      <View className="flex-row items-center gap-2">
        <Button title="−−" variant="secondary" size="sm" accessibilityLabel={`${label}: down a lot`} disabled={disabled || value <= min} onPress={() => move(-big)} />
        <Button title="−" variant="secondary" size="sm" accessibilityLabel={`${label}: down`} disabled={disabled || value <= min} onPress={() => move(-step)} />
        <Text className="min-w-[110px] text-center text-base font-semibold text-slate-900">{format(value)}</Text>
        <Button title="+" variant="secondary" size="sm" accessibilityLabel={`${label}: up`} disabled={disabled || value >= max} onPress={() => move(step)} />
        <Button title="++" variant="secondary" size="sm" accessibilityLabel={`${label}: up a lot`} disabled={disabled || value >= max} onPress={() => move(big)} />
      </View>
    </View>
  );
}
