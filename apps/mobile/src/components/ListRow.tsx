import type { ReactNode } from "react";
import { Text, View } from "react-native";

import { cn } from "@/lib/cn";

export interface ListRowProps {
  title: string;
  subtitle?: string;
  /** Inline elements after the title, e.g. badges. */
  badges?: ReactNode;
  /** Right-aligned actions. Wraps below the text on narrow screens. */
  actions?: ReactNode;
  last?: boolean;
}

/** A row in a simple list/table: title + subtitle on the left, actions on the right. */
export function ListRow({ title, subtitle, badges, actions, last = false }: ListRowProps) {
  return (
    <View
      className={cn(
        "flex-row flex-wrap items-center justify-between gap-3 py-3",
        !last && "border-b border-slate-100",
      )}
    >
      <View className="min-w-[200px] flex-1 gap-1">
        <View className="flex-row flex-wrap items-center gap-2">
          <Text className="text-base font-medium text-slate-900">{title}</Text>
          {badges}
        </View>
        {subtitle ? <Text className="text-sm text-slate-500">{subtitle}</Text> : null}
      </View>
      {actions ? <View className="flex-row flex-wrap items-center gap-2">{actions}</View> : null}
    </View>
  );
}

export function EmptyRow({ message }: { message: string }) {
  return <Text className="py-3 text-sm text-slate-500">{message}</Text>;
}
