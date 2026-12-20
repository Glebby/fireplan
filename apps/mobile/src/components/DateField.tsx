import { TextField } from "./TextField";

export interface DateFieldProps {
  label: string;
  /** YYYY-MM-DD, or "" when empty. */
  value: string;
  onChange: (value: string) => void;
  /** Latest selectable date, YYYY-MM-DD. */
  max?: string;
  error?: string | null;
  hint?: string;
  className?: string;
}

/** Native fallback: a plain text field expecting YYYY-MM-DD (the web build uses a date picker). */
export function DateField({ label, value, onChange, error, hint, className }: DateFieldProps) {
  return (
    <TextField
      label={label}
      value={value}
      onChangeText={onChange}
      placeholder="YYYY-MM-DD"
      keyboardType="numbers-and-punctuation"
      autoCapitalize="none"
      maxLength={10}
      error={error}
      hint={hint ?? "Format: YYYY-MM-DD"}
      className={className}
    />
  );
}
