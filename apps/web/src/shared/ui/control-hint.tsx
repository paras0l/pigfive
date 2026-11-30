"use client";

import { useEffect, useId, useRef, type ComponentProps } from "react";

export function ControlHintSupport() {
  useEffect(() => {
    async function loadSupport() {
      if (!("popover" in HTMLElement.prototype)) await import("@oddbird/popover-polyfill");
      if (!("interestForElement" in HTMLButtonElement.prototype)) await import("interestfor");
    }
    void loadSupport();
  }, []);
  return null;
}

function bindHintInteractions(control: HTMLElement, hint: HTMLElement, anchor: HTMLElement, signal: AbortSignal) {
  const nativeInvoker = control instanceof HTMLButtonElement;
  const labels = "labels" in control ? (control.labels as NodeListOf<HTMLLabelElement> | null) : null;
  const targets = new Set<HTMLElement>([control, ...Array.from(labels ?? [])]);
  const options = { signal };
  let timer: number | undefined;
  let longPressed = false;
  const cancel = () => window.clearTimeout(timer);
  const show = () => {
    if (hint.isConnected && !control.matches(":disabled")) hint.showPopover?.({ source: anchor });
  };
  const leave = () => {
    cancel();
    timer = window.setTimeout(() => {
      if (!control.matches(":focus-visible") && !hint.matches(":hover") &&
          !Array.from(targets).some((target) => target.matches(":hover"))) hint.hidePopover?.();
    }, 140);
  };

  for (const target of targets) {
    // Fields, their labels and disclosure summaries cannot use native interestfor.
    if (!nativeInvoker || target !== control) {
      target.addEventListener("pointerenter", (event) => {
        cancel();
        if (event.pointerType !== "touch") timer = window.setTimeout(show, 320);
      }, options);
      target.addEventListener("pointerleave", leave, options);
    }
    target.addEventListener("pointerdown", (event) => {
      cancel();
      longPressed = false;
      if (event.pointerType === "touch") timer = window.setTimeout(() => {
        longPressed = true;
        show();
      }, 550);
    }, options);
    target.addEventListener("pointerup", cancel, options);
    target.addEventListener("pointercancel", cancel, options);
    // A held touch opens help. Suppress the click some browsers synthesize on release.
    target.addEventListener("touchend", (event) => {
      if (longPressed && event.cancelable) event.preventDefault();
    }, { signal, passive: false });
    target.addEventListener("click", (event) => {
      if (!longPressed || event.detail === 0) return;
      longPressed = false;
      event.preventDefault();
      event.stopPropagation();
    }, { signal, capture: true });
  }
  if (!nativeInvoker) {
    control.addEventListener("focus", () => {
      cancel();
      if (control.matches(":focus-visible")) show();
    }, options);
    control.addEventListener("blur", leave, options);
  }
  if (!nativeInvoker || targets.size > 1) {
    hint.addEventListener("pointerenter", cancel, options);
    hint.addEventListener("pointerleave", leave, options);
  }
  signal.addEventListener("abort", cancel, { once: true });
}

type HintPlacement = "top" | "right";

export function ControlHint({ id, htmlFor, placement = "top", trigger = "interest", children }: {
  id: string;
  htmlFor: string;
  placement?: HintPlacement;
  trigger?: "interest" | "click";
  children: string;
}) {
  const ref = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    const hint = ref.current;
    const control = document.getElementById(htmlFor);
    if (!hint || !control) return;
    const events = new AbortController();
    // A visually hidden skin radio is represented by its full-size preview label.
    const anchor = control instanceof HTMLInputElement && control.type === "radio"
      ? control.labels?.[0] ?? control : control;
    const name = `--control-hint-${id.replace(/[^\w-]/g, "-")}`;
    anchor.style.setProperty("anchor-name", name);
    hint.style.setProperty("position-anchor", name);
    if (trigger === "interest") {
      // Some browsers support popovers but interpret the newer hint type as manual.
      if (hint.popover === "manual") hint.popover = "auto";
      bindHintInteractions(control, hint, anchor, events.signal);
    }

    if (!globalThis.CSS?.supports?.("position-area: top")) {
      const place = () => {
        const box = anchor.getBoundingClientRect();
        const width = hint.offsetWidth;
        const height = hint.offsetHeight;
        const above = box.top - 6 - height;
        const below = box.bottom + 6;
        let x = box.left + (box.width - width) / 2;
        let y = above >= 8 ? above : below;
        if (placement === "right") {
          const fitsRight = box.right + 6 + width <= innerWidth - 8;
          const left = box.left - 6 - width;
          if (fitsRight || left >= 8) {
            x = fitsRight ? box.right + 6 : left;
            y = box.top + (box.height - height) / 2;
          } else {
            x = box.left;
            y = below + height <= innerHeight - 8 ? below : above;
          }
        }
        hint.style.left = `${Math.max(8, Math.min(x, innerWidth - width - 8))}px`;
        hint.style.top = `${Math.max(8, Math.min(y, innerHeight - height - 8))}px`;
      };
      let positioning: AbortController | undefined;
      hint.addEventListener("toggle", (event) => {
        positioning?.abort();
        if (event.newState !== "open") return;
        positioning = new AbortController();
        const options = { signal: positioning.signal, capture: true, passive: true };
        place();
        window.addEventListener("resize", place, options);
        window.addEventListener("scroll", place, options);
        if (trigger === "click" && typeof ResizeObserver !== "undefined") {
          const resize = new ResizeObserver(place);
          resize.observe(hint);
          positioning.signal.addEventListener("abort", () => resize.disconnect(), { once: true });
        }
      }, { signal: events.signal });
      events.signal.addEventListener("abort", () => positioning?.abort(), { once: true });
    }
    return () => {
      events.abort();
      anchor.style.removeProperty("anchor-name");
    };
  }, [id, htmlFor, placement, trigger]);

  return (
    <span ref={ref} className="control-hint" popover={trigger === "click" ? "auto" : "hint"}
      role={trigger === "click" ? "status" : "tooltip"} id={id} data-placement={placement}>
      <span className="control-hint-copy">{children}</span>
    </span>
  );
}

export function HintButton({ hint, hintPlacement, id, children, "aria-describedby": describedBy, ...props }:
  ComponentProps<"button"> & { hint?: string; hintPlacement?: HintPlacement }) {
  const uniqueId = useId();
  const buttonId = id ?? uniqueId;
  if (!hint) return <button {...props} id={id} aria-describedby={describedBy}>{children}</button>;
  const hintId = `${uniqueId}-hint`;
  return (
    <>
      <button {...props} id={buttonId} {...{ interestfor: hintId }}
        aria-describedby={[describedBy, hintId].filter(Boolean).join(" ")}>
        {children}
      </button>
      <ControlHint id={hintId} htmlFor={buttonId} placement={hintPlacement}>{hint}</ControlHint>
    </>
  );
}
