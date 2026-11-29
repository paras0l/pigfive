"use client";

import { type ComponentPropsWithoutRef, useLayoutEffect, useRef } from "react";

import { animateModal, canAnimateModal, modalTriggerShape } from "./modal-motion";

export function openModalFrom(button: HTMLButtonElement, open: () => void) {
  button.focus({ preventScroll: true });
  open();
}

export function dismissModalFrom(control: HTMLElement, afterDismiss?: () => void) {
  control.closest("dialog")?.dispatchEvent(
    new CustomEvent("cancel", { cancelable: true, detail: afterDismiss }),
  );
}

interface ModalProps extends Omit<
  ComponentPropsWithoutRef<"dialog">,
  "open" | "onClose" | "onCancel" | "onClick"
> {
  onDismiss: () => void;
  dismissDisabled?: boolean;
  dismissOnBackdrop?: boolean;
  initialFocus?: string;
  fromTrigger?: boolean;
}

export function Modal({
  onDismiss,
  dismissDisabled = false,
  dismissOnBackdrop = false,
  initialFocus,
  fromTrigger = true,
  ...props
}: ModalProps) {
  const initialOptions = useRef({ initialFocus, fromTrigger });
  const modal = useRef<HTMLDialogElement>(null);
  const opener = useRef<HTMLButtonElement | null>(null);
  const animations = useRef<ReturnType<typeof animateModal> | null>(null);
  const afterDismiss = useRef<(() => void) | undefined>(undefined);
  const mounted = useRef(false);

  useLayoutEffect(() => {
    const dialog = modal.current;
    if (!dialog) return;
    mounted.current = true;

    const active = document.activeElement;
    const trigger = initialOptions.current.fromTrigger &&
      active instanceof HTMLButtonElement &&
      active.getAttribute("aria-haspopup") === "dialog"
      ? active
      : null;
    opener.current = trigger;
    const shape = canAnimateModal(dialog) ? modalTriggerShape(trigger) : null;

    dialog.showModal();
    const focusSelector = initialOptions.current.initialFocus;
    if (focusSelector) dialog.querySelector<HTMLElement>(focusSelector)?.focus();

    if (canAnimateModal(dialog)) {
      if (shape) trigger?.setAttribute("data-modal-trigger-hidden", "");
      const opening = animateModal(dialog, shape, false);
      animations.current = opening;
      void opening[0].finished.then(() => {
        if (animations.current !== opening || dialog.hasAttribute("data-modal-closing")) return;
        opening.forEach((animation) => animation.cancel());
        animations.current = null;
      }, () => {});
    }

    return () => {
      mounted.current = false;
      dialog.removeAttribute("data-modal-closing");
      trigger?.removeAttribute("data-modal-trigger-hidden");
      animations.current?.forEach((animation) => animation.cancel());
      animations.current = null;
      if (dialog.open) dialog.close();
    };
  }, []);

  function dismiss(dialog: HTMLDialogElement, callback?: () => void) {
    if (dismissDisabled || !dialog.open || dialog.hasAttribute("data-modal-closing")) return;
    afterDismiss.current = callback;

    if (!canAnimateModal(dialog)) {
      dialog.close();
      return;
    }

    dialog.setAttribute("data-modal-closing", "");
    if (animations.current) {
      animations.current.forEach((animation) => animation.reverse());
    } else {
      animations.current = animateModal(dialog, modalTriggerShape(opener.current), true);
    }
    const finish = () => {
      if (mounted.current && dialog.open && dialog.hasAttribute("data-modal-closing")) {
        dialog.close();
      }
    };
    void animations.current[0].finished.then(finish, finish);
  }

  return (
    <dialog
      {...props}
      ref={modal}
      data-ui-anchor="modal"
      onCancel={(event) => {
        event.preventDefault();
        const request = event.nativeEvent;
        const callback = request instanceof CustomEvent && typeof request.detail === "function"
          ? request.detail
          : undefined;
        dismiss(event.currentTarget, callback);
      }}
      onClose={(event) => {
        if (!mounted.current || event.currentTarget.open) return;
        const callback = afterDismiss.current;
        afterDismiss.current = undefined;
        opener.current?.removeAttribute("data-modal-trigger-hidden");
        onDismiss();
        callback?.();
      }}
      onKeyDownCapture={(event) => {
        if (event.currentTarget.hasAttribute("data-modal-closing")) event.preventDefault();
      }}
      onClick={(event) => {
        if (!dismissOnBackdrop || event.target !== event.currentTarget) return;
        const bounds = event.currentTarget.getBoundingClientRect();
        if (
          event.clientX < bounds.left || event.clientX > bounds.right ||
          event.clientY < bounds.top || event.clientY > bounds.bottom
        ) dismiss(event.currentTarget);
      }}
    />
  );
}
