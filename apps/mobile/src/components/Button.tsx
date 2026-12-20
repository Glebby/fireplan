import { ActivityIndicator, Pressable, Text } from "react-native";

import { cn } from "@/lib/cn";

type Variant = "primary" | "secondary" | "danger" | "ghost";
type Size = "sm" | "md";

const container: Record<Variant, string> = {
  primary: "bg-brand-700 border-brand-700 active:bg-brand-800 web:hover:bg-brand-800",
  secondary: "bg-white border-slate-300 active:bg-slate-100 web:hover:bg-slate-50",
  danger: "bg-red-600 border-red-600 active:bg-red-700 web:hover:bg-red-700",
  ghost: "bg-transparent border-transparent active:bg-slate-100 web:hover:bg-slate-100",
};

const label: Record<Variant, string> = {
  primary: "text-white",
  secondary: "text-slate-800",
  danger: "text-white",
  ghost: "text-brand-700",
};

const sizes: Record<Size, { box: string; text: string }> = {
  sm: { box: "px-3 py-1.5 rounded-md", text: "text-sm" },
  md: { box: "px-4 py-2.5 rounded-lg", text: "text-base" },
};

export interface ButtonProps {
  title: string;
  onPress?: () => void;
  variant?: Variant;
  size?: Size;
  disabled?: boolean;
  loading?: boolean;
  className?: string;
  accessibilityLabel?: string;
}

export function Button({
  title,
  onPress,
  variant = "primary",
  size = "md",
  disabled = false,
  loading = false,
  className,
  accessibilityLabel,
}: ButtonProps) {
  const inactive = disabled || loading;
  return (
    <Pressable
      accessibilityRole="button"
      accessibilityLabel={accessibilityLabel ?? title}
      accessibilityState={{ disabled: inactive, busy: loading }}
      disabled={inactive}
      onPress={onPress}
      className={cn(
        "flex-row items-center justify-center gap-2 border web:transition-colors",
        container[variant],
        sizes[size].box,
        inactive && "opacity-50",
        className,
      )}
    >
      {loading ? (
        <ActivityIndicator size="small" color={variant === "secondary" || variant === "ghost" ? "#0f766e" : "#fff"} />
      ) : null}
      <Text className={cn("font-semibold", label[variant], sizes[size].text)}>{title}</Text>
    </Pressable>
  );
}
