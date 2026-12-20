import { useId } from "react";
import { Text, View } from "react-native";

import { cn } from "@/lib/cn";

import type { SelectProps } from "./Select";

export type { SelectOption, SelectProps } from "./Select";

/** Web: the browser's native <select>. */
export function Select<T extends string>({
  label,
  value,
  options,
  onChange,
  placeholder = "Choose…",
  allowEmpty = false,
  onClear,
  error,
  hint,
  disabled = false,
  className,
}: SelectProps<T>) {
  const id = useId();
  return (
    <View className={cn("gap-1.5", className)}>
      <label htmlFor={id}>
        <Text className="text-sm font-medium text-slate-700">{label}</Text>
      </label>
      <select
        id={id}
        value={value}
        disabled={disabled}
        aria-invalid={error ? true : undefined}
        onChange={(event) => {
          const next = event.target.value;
          if (next === "") onClear?.();
          else onChange(next as T);
        }}
        className={cn(
          "rounded-lg border bg-white px-3 py-2 text-base text-slate-900 outline-none",
          error ? "border-red-400" : "border-slate-300 focus:border-brand-600",
          disabled && "opacity-60",
        )}
        style={{ fontFamily: "inherit", minHeight: 44 }}
      >
        {value === "" || allowEmpty ? (
          <option value="" disabled={!allowEmpty}>
            {placeholder}
          </option>
        ) : null}
        {options.map((option) => (
          <option key={option.value} value={option.value}>
            {option.label}
          </option>
        ))}
      </select>
      {error ? (
        <Text className="text-sm text-red-600">{error}</Text>
      ) : hint ? (
        <Text className="text-sm text-slate-500">{hint}</Text>
      ) : null}
    </View>
  );
}
