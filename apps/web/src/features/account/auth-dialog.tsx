"use client";

import { useLayoutEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

export function AuthDialog({
  titleId,
  descriptionId,
  closingDisabled = false,
  onClose,
  children,
}: {
  titleId: string;
  descriptionId: string;
  closingDisabled?: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const dialogRef = useRef<HTMLDialogElement>(null);

  useLayoutEffect(() => {
    const dialog = dialogRef.current;
    dialog?.showModal();
    dialog?.querySelector<HTMLElement>("[data-dialog-initial-focus], input")?.focus();
    return () => dialog?.close();
  }, []);

  return createPortal(
    <dialog
      ref={dialogRef}
      className="experience-login-panel"
      data-ui-anchor="modal"
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      onCancel={(event) => {
        event.preventDefault();
        if (!closingDisabled) onClose();
      }}
    >
      {children}
    </dialog>,
    document.body,
  );
}
