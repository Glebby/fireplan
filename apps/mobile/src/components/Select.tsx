import { useState } from "react";
import { Modal, Pressable, ScrollView, Text, View } from "react-native";

import { cn } from "@/lib/cn";

import { MODAL_ANIMATION } from "./modal";

export interface SelectOption<T extends string> {
  value: T;
  label: string;
}

export interface SelectProps<T extends string> {
  label: string;
  value: T | "";
  options: readonly SelectOption<T>[];
  onChange: (value: T) => void;
  /** Shown when nothing is selected; also offered as a choice when `allowEmpty`. */
  placeholder?: string;
  allowEmpty?: boolean;
  onClear?: () => void;
  error?: string | null;
  hint?: string;
  disabled?: boolean;
  className?: string;
}

/** Native fallback: a button that opens a list in a modal (the web build uses <select>). */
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
  const [open, setOpen] = useState(false);
  const current = options.find((o) => o.value === value);
  return (
    <View className={cn("gap-1.5", className)}>
      <Text className="text-sm font-medium text-slate-700">{label}</Text>
      <Pressable
        accessibilityRole="button"
        accessibilityLabel={label}
        disabled={disabled}
        onPress={() => setOpen(true)}
        className={cn(
          "rounded-lg border bg-white px-3 py-2.5",
          error ? "border-red-400" : "border-slate-300",
          disabled && "opacity-60",
        )}
      >
        <Text className={current ? "text-base text-slate-900" : "text-base text-slate-400"}>
          {current?.label ?? placeholder}
        </Text>
      </Pressable>
      {error ? (
        <Text className="text-sm text-red-600">{error}</Text>
      ) : hint ? (
        <Text className="text-sm text-slate-500">{hint}</Text>
      ) : null}
      <Modal visible={open} transparent animationType={MODAL_ANIMATION} onRequestClose={() => setOpen(false)}>
        <View className="flex-1 items-center justify-center p-4">
          <Pressable className="absolute inset-0 bg-slate-900/40" onPress={() => setOpen(false)} />
          <View className="max-h-[80%] w-full max-w-md rounded-xl bg-white p-2 shadow-xl">
            <ScrollView>
              {allowEmpty ? (
                <Pressable
                  className="rounded-md px-3 py-2.5"
                  onPress={() => {
                    onClear?.();
                    setOpen(false);
                  }}
                >
                  <Text className="text-base text-slate-500">{placeholder}</Text>
                </Pressable>
              ) : null}
              {options.map((option) => (
                <Pressable
                  key={option.value}
                  accessibilityRole="button"
                  className={cn("rounded-md px-3 py-2.5", option.value === value && "bg-brand-50")}
                  onPress={() => {
                    onChange(option.value);
                    setOpen(false);
                  }}
                >
                  <Text className="text-base text-slate-900">{option.label}</Text>
                </Pressable>
              ))}
            </ScrollView>
          </View>
        </View>
      </Modal>
    </View>
  );
}
