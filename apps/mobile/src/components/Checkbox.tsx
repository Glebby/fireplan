import { Pressable, Text, View } from "react-native";

import { cn } from "@/lib/cn";

export interface CheckboxProps {
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
  disabled?: boolean;
  hint?: string;
}

export function Checkbox({ label, checked, onChange, disabled = false, hint }: CheckboxProps) {
  return (
    <Pressable
      // aria-* props, not accessibilityState: React Native Web no longer maps the latter.
      role="checkbox"
      aria-checked={checked}
      aria-disabled={disabled}
      disabled={disabled}
      onPress={() => onChange(!checked)}
      className={cn("flex-row items-start gap-3", disabled && "opacity-60")}
    >
      <View
        className={cn(
          "mt-0.5 h-5 w-5 items-center justify-center rounded border",
          checked ? "border-brand-700 bg-brand-700" : "border-slate-400 bg-white",
        )}
      >
        {checked ? <Text className="text-xs font-bold leading-4 text-white">✓</Text> : null}
      </View>
      <View className="flex-1">
        <Text className="text-base text-slate-800">{label}</Text>
        {hint ? <Text className="mt-0.5 text-sm text-slate-500">{hint}</Text> : null}
      </View>
    </Pressable>
  );
}
