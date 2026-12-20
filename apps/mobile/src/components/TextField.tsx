import { Text, TextInput, View, type TextInputProps } from "react-native";

import { cn } from "@/lib/cn";

export interface TextFieldProps
  extends Pick<
    TextInputProps,
    | "value"
    | "onChangeText"
    | "placeholder"
    | "secureTextEntry"
    | "keyboardType"
    | "autoComplete"
    | "autoCapitalize"
    | "autoFocus"
    | "onSubmitEditing"
    | "returnKeyType"
    | "maxLength"
    | "inputMode"
  > {
  label: string;
  error?: string | null;
  hint?: string;
  editable?: boolean;
  className?: string;
}

export function TextField({ label, error, hint, editable = true, className, ...input }: TextFieldProps) {
  return (
    <View className={cn("gap-1.5", className)}>
      <Text className="text-sm font-medium text-slate-700">{label}</Text>
      <TextInput
        accessibilityLabel={label}
        editable={editable}
        placeholderTextColor="#94a3b8"
        className={cn(
          "rounded-lg border bg-white px-3 py-2.5 text-base text-slate-900 web:outline-none",
          error ? "border-red-400" : "border-slate-300 focus:border-brand-600",
          !editable && "bg-slate-100 text-slate-500",
        )}
        {...input}
      />
      {error ? (
        <Text className="text-sm text-red-600">{error}</Text>
      ) : hint ? (
        <Text className="text-sm text-slate-500">{hint}</Text>
      ) : null}
    </View>
  );
}
