import "../global.css";

import { QueryClientProvider } from "@tanstack/react-query";
import { Stack } from "expo-router";
import { StatusBar } from "expo-status-bar";
import { useState } from "react";
import { SafeAreaProvider } from "react-native-safe-area-context";

import { createQueryClient } from "@/api/query-client";
import { DisclaimerGate } from "@/features/disclaimer/DisclaimerGate";

export default function RootLayout() {
  const [queryClient] = useState(createQueryClient);
  return (
    <SafeAreaProvider>
      <QueryClientProvider client={queryClient}>
        <DisclaimerGate>
          <Stack screenOptions={{ headerShown: false, contentStyle: { backgroundColor: "#f8fafc" } }} />
        </DisclaimerGate>
        <StatusBar style="dark" />
      </QueryClientProvider>
    </SafeAreaProvider>
  );
}
