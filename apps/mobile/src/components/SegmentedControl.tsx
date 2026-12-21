import { Pressable, Text, View } from "react-native";

import { cn } from "@/lib/cn";

export interface SegmentOption<T extends string> {
  value: T;
  label: string;
}

export interface SegmentedControlProps<T extends string> {
  label?: string;
  options: readonly SegmentOption<T>[];
  value: T;
  onChange: (value: T) => void;
  disabled?: boolean;
  className?: string;
}

export function SegmentedControl<T extends string>({
  label,
  options,
  value,
  onChange,
  disabled = false,
  className,
}: SegmentedControlProps<T>) {
  return (
    <View className={cn("gap-1.5", className)}>
      {label ? <Text className="text-sm font-medium text-slate-700">{label}</Text> : null}
      <View
        accessibilityRole="radiogroup"
        accessibilityLabel={label}
        className="flex-row self-start rounded-lg border border-slate-300 bg-slate-100 p-1"
      >
        {options.map((option) => {
          const selected = option.value === value;
          return (
            <Pressable
              key={option.value}
              role="radio"
              aria-checked={selected}
              aria-disabled={disabled}
              disabled={disabled}
              onPress={() => onChange(option.value)}
              className={cn(
                "rounded-md px-3 py-1.5",
                selected ? "bg-white shadow-sm" : "web:hover:bg-slate-200",
                disabled && "opacity-60",
              )}
            >
              <Text
                className={cn(
                  "text-sm",
                  selected ? "font-semibold text-slate-900" : "text-slate-600",
                )}
              >
                {option.label}
              </Text>
            </Pressable>
          );
        })}
      </View>
    </View>
  );
}
