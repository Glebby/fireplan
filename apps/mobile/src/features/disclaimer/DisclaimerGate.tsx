import { useEffect, useState, type ReactNode } from "react";
import { Modal, ScrollView, Text, View } from "react-native";

import { Button } from "@/components";
import { MODAL_ANIMATION } from "@/components/modal";
import { getItem, setItem } from "@/lib/storage";

const STORAGE_KEY = "fireplan.disclaimer.v1";

export const DISCLAIMER_POINTS = [
  "fireplan is a tool for exploring your own finances. It does not give financial, investment, tax or pension advice, and nothing it shows is a recommendation.",
  "Projections are estimates. They depend on assumptions about investment returns, inflation, tax rules and the information you enter — real outcomes will differ, possibly by a lot.",
  "Before making financial decisions, consider speaking to a regulated financial adviser. In the UK, MoneyHelper and Pension Wise offer free, impartial guidance.",
] as const;

/** Shows the "not financial advice" notice until it has been acknowledged once on this device. */
export function DisclaimerGate({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<"loading" | "pending" | "acknowledged">("loading");

  useEffect(() => {
    let cancelled = false;
    void getItem(STORAGE_KEY).then((value) => {
      if (!cancelled) setStatus(value ? "acknowledged" : "pending");
    });
    return () => {
      cancelled = true;
    };
  }, []);

  const acknowledge = () => {
    setStatus("acknowledged");
    void setItem(STORAGE_KEY, new Date().toISOString());
  };

  return (
    <>
      {children}
      <Modal visible={status === "pending"} transparent animationType={MODAL_ANIMATION}>
        <View className="flex-1 items-center justify-center bg-slate-900/50 p-4">
          <View
            accessibilityRole="alert"
            aria-modal
            className="max-h-full w-full max-w-lg rounded-xl bg-white shadow-xl"
          >
            <ScrollView contentContainerClassName="gap-4 p-6">
              <Text accessibilityRole="header" className="text-xl font-bold text-slate-900">
                fireplan is not financial advice
              </Text>
              {DISCLAIMER_POINTS.map((point) => (
                <Text key={point} className="text-base leading-6 text-slate-600">
                  {point}
                </Text>
              ))}
              <Button title="I understand" onPress={acknowledge} className="mt-2 self-end" />
            </ScrollView>
          </View>
        </View>
      </Modal>
    </>
  );
}
