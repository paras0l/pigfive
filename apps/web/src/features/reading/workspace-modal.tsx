"use client";

import { useLayoutEffect, useRef } from "react";
import type { ComponentPropsWithoutRef } from "react";

export function WorkspaceModal({
  className,
  onDismiss,
  ...props
}: Omit<ComponentPropsWithoutRef<"dialog">, "onClose" | "open"> & {
  onDismiss: () => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useLayoutEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal();
    return () => {
      if (dialog?.open) dialog.close();
    };
  }, []);

  return (
    <dialog
      {...props}
      ref={ref}
      className={`workspace-modal ${className ?? ""}`}
      onClose={(event) => {
        if (!event.currentTarget.open) onDismiss();
      }}
    />
  );
}
