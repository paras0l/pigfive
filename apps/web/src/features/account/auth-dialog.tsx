"use client";

import type { ReactNode } from "react";
import { createPortal } from "react-dom";

import { Modal } from "../../shared/ui/modal";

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
  return createPortal(
    <Modal
      className="experience-login-panel"
      aria-labelledby={titleId}
      aria-describedby={descriptionId}
      initialFocus="[data-dialog-initial-focus], input:not([type=hidden])"
      dismissDisabled={closingDisabled}
      onDismiss={onClose}
    >
      {children}
    </Modal>,
    document.body,
  );
}
