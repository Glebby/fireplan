import { View } from "react-native";

import { Button } from "./Button";

export interface FormActionsProps {
  submitLabel: string;
  onSubmit: () => void;
  onCancel: () => void;
  /** Saving: the submit button spins and cancel is disabled. */
  pending?: boolean;
  disabled?: boolean;
}

/** A form's submit + cancel buttons. */
export function FormActions({ submitLabel, onSubmit, onCancel, pending = false, disabled = false }: FormActionsProps) {
  return (
    <View className="flex-row gap-3">
      <Button title={submitLabel} onPress={onSubmit} loading={pending} disabled={disabled} />
      <Button title="Cancel" variant="secondary" onPress={onCancel} disabled={pending} />
    </View>
  );
}
