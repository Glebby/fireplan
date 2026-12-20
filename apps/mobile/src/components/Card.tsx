import type { ReactNode } from "react";
import { Text, View } from "react-native";

import { cn } from "@/lib/cn";

export interface CardProps {
  title?: string;
  description?: string;
  /** Rendered at the right of the header, e.g. an action button. */
  action?: ReactNode;
  children?: ReactNode;
  className?: string;
}

export function Card({ title, description, action, children, className }: CardProps) {
  return (
    <View className={cn("rounded-xl border border-slate-200 bg-white p-5 shadow-sm", className)}>
      {title || action ? (
        <View className="mb-4 flex-row items-start justify-between gap-4">
          <View className="flex-1">
            {title ? (
              <Text accessibilityRole="header" className="text-lg font-semibold text-slate-900">
                {title}
              </Text>
            ) : null}
            {description ? (
              <Text className="mt-1 text-sm text-slate-500">{description}</Text>
            ) : null}
          </View>
          {action}
        </View>
      ) : null}
      {children}
    </View>
  );
}
