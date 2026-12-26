import { ConfirmDialog } from "./ConfirmDialog";

export interface DeleteDialogProps<T extends { id: string; name: string }> {
  /** The item to confirm deleting; null hides the dialog. */
  item: T | null;
  /** What deleting means, e.g. "This can't be undone." */
  message: string;
  /** A delete mutation taking the item's id (its error is shown in the dialog). */
  mutation: {
    mutate: (id: string, options: { onSuccess: () => void }) => void;
    isPending: boolean;
    error: unknown;
  };
  onClose: () => void;
  onDeleted?: (item: T) => void;
}

/** "Delete <name>?" confirmation for a list row. */
export function DeleteDialog<T extends { id: string; name: string }>({
  item,
  message,
  mutation,
  onClose,
  onDeleted,
}: DeleteDialogProps<T>) {
  return (
    <ConfirmDialog
      visible={item !== null}
      title={`Delete ${item?.name ?? ""}?`}
      message={message}
      confirmLabel="Delete"
      destructive
      loading={mutation.isPending}
      error={mutation.error}
      onCancel={onClose}
      onConfirm={() => {
        if (!item) return;
        mutation.mutate(item.id, {
          onSuccess: () => {
            onDeleted?.(item);
            onClose();
          },
        });
      }}
    />
  );
}
