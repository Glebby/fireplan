import { Modal, Pressable, Text, View } from "react-native";

import { errorMessage } from "@/api/errors";

import { Button } from "./Button";
import { MODAL_ANIMATION } from "./modal";
import { Notice } from "./Notice";

export interface ConfirmDialogProps {
  visible: boolean;
  title: string;
  message: string;
  confirmLabel?: string;
  cancelLabel?: string;
  destructive?: boolean;
  loading?: boolean;
  /** Shown inside the dialog, e.g. a 409 from the API. */
  error?: unknown;
  onConfirm: () => void;
  onCancel: () => void;
}

export function ConfirmDialog({
  visible,
  title,
  message,
  confirmLabel = "Confirm",
  cancelLabel = "Cancel",
  destructive = false,
  loading = false,
  error,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  return (
    <Modal visible={visible} transparent animationType={MODAL_ANIMATION} onRequestClose={onCancel}>
      <View className="flex-1 items-center justify-center p-4">
        <Pressable
          accessibilityLabel="Close dialog"
          onPress={loading ? undefined : onCancel}
          className="absolute inset-0 bg-slate-900/40"
        />
        <View
          accessibilityRole="alert"
          aria-modal
          className="w-full max-w-md gap-4 rounded-xl bg-white p-6 shadow-xl"
        >
          <Text accessibilityRole="header" className="text-lg font-semibold text-slate-900">
            {title}
          </Text>
          <Text className="text-base leading-6 text-slate-600">{message}</Text>
          {error ? <Notice tone="error" message={errorMessage(error)} /> : null}
          <View className="flex-row justify-end gap-3">
            <Button title={cancelLabel} variant="secondary" onPress={onCancel} disabled={loading} />
            <Button
              title={confirmLabel}
              variant={destructive ? "danger" : "primary"}
              onPress={onConfirm}
              loading={loading}
            />
          </View>
        </View>
      </View>
    </Modal>
  );
}
