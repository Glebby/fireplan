import { ActivityIndicator, Text, View } from "react-native";

import { errorMessage } from "@/api/errors";
import { cn } from "@/lib/cn";

import { Button } from "./Button";

export function LoadingState({ label = "Loading…", className }: { label?: string; className?: string }) {
  return (
    <View className={cn("flex-row items-center gap-3 py-4", className)}>
      <ActivityIndicator color="#0f766e" />
      <Text className="text-sm text-slate-500">{label}</Text>
    </View>
  );
}

export function ErrorState({
  error,
  onRetry,
  className,
}: {
  error: unknown;
  onRetry?: () => void;
  className?: string;
}) {
  return (
    <View
      accessibilityRole="alert"
      className={cn("gap-3 rounded-lg border border-red-200 bg-red-50 p-4", className)}
    >
      <Text className="text-sm text-red-800">{errorMessage(error)}</Text>
      {onRetry ? (
        <Button title="Try again" variant="secondary" size="sm" onPress={onRetry} className="self-start" />
      ) : null}
    </View>
  );
}

export function FullScreenLoading() {
  return (
    <View className="flex-1 items-center justify-center bg-slate-50">
      <LoadingState />
    </View>
  );
}
