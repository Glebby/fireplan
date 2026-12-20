import type { ReactNode } from "react";
import { ScrollView, Text, View } from "react-native";

export interface ScreenProps {
  title: string;
  subtitle?: string;
  children: ReactNode;
}

/** Scrollable page body with a constrained, centred content column. */
export function Screen({ title, subtitle, children }: ScreenProps) {
  return (
    <ScrollView className="flex-1 bg-slate-50" contentContainerClassName="px-4 py-6 md:px-8 md:py-10">
      <View className="mx-auto w-full max-w-3xl gap-6">
        <View className="gap-1">
          <Text accessibilityRole="header" className="text-2xl font-bold text-slate-900">
            {title}
          </Text>
          {subtitle ? <Text className="text-base text-slate-500">{subtitle}</Text> : null}
        </View>
        {children}
      </View>
    </ScrollView>
  );
}
