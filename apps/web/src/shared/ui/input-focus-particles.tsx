"use client";

import { useEffect } from "react";

const fields = `
  input:not([type='hidden'], [type='button'], [type='reset'], [type='submit'], [type='image']),
  textarea, select, .app-select-trigger
`;
const focusSurfaces = "[data-ui-anchor='toggle-control'], [data-ui-anchor='theme-card'], .asset-search, .context-locator";

// Edge positions are percentages. Each particle moves a short distance away from the field.
const particles = [
  { x: 0, y: 24, dx: -20, dy: -13, delay: 0 },
  { x: 0, y: 72, dx: -15, dy: 9, delay: 63 },
  { x: 12, y: 0, dx: -10, dy: -17, delay: 22 },
  { x: 31, y: 100, dx: -12, dy: 14, delay: 45 },
  { x: 39, y: 0, dx: 3, dy: -12, delay: 71 },
  { x: 59, y: 100, dx: 2, dy: 17, delay: 0 },
  { x: 68, y: 0, dx: 6, dy: -19, delay: 44 },
  { x: 83, y: 100, dx: 10, dy: 11, delay: 78 },
  { x: 93, y: 0, dx: 13, dy: -11, delay: 12 },
  { x: 100, y: 35, dx: 18, dy: -10, delay: 32 },
  { x: 100, y: 67, dx: 15, dy: 6, delay: 66 },
  { x: 96, y: 100, dx: 11, dy: 16, delay: 15 },
];

export function InputFocusParticles() {
  useEffect(() => {
    const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
    const forcedColors = window.matchMedia("(forced-colors: active)");
    let overlay: HTMLElement | undefined;
    let frame = 0;
    let cleanupTimer = 0;

    function clearParticles() {
      overlay?.remove();
      overlay = undefined;
      window.clearTimeout(cleanupTimer);
    }

    function stop() {
      window.cancelAnimationFrame(frame);
      clearParticles();
    }

    function showParticles(field: HTMLElement) {
      if (
        document.activeElement !== field ||
        field.matches(":disabled, [aria-disabled='true']") ||
        field.closest("[data-motion='reduced'], .reduced-motion") ||
        reducedMotion.matches ||
        forcedColors.matches
      ) return;

      // These controls render their visible focus state around a larger surface.
      const surface = field.closest(focusSurfaces) ?? field;
      const rect = surface.getBoundingClientRect();
      if (!rect.width || !rect.height) return;

      const burst = document.createElement("span");
      burst.className = "input-focus-particles";
      burst.setAttribute("data-input-focus-particles", "");
      burst.setAttribute("aria-hidden", "true");
      for (const { x, y, dx, dy, delay } of particles) {
        const particle = document.createElement("span");
        particle.style.left = `${rect.left + rect.width * x / 100}px`;
        particle.style.top = `${rect.top + rect.height * y / 100}px`;
        particle.style.setProperty("--particle-x", `${dx}px`);
        particle.style.setProperty("--particle-y", `${dy}px`);
        particle.style.animationDelay = `${delay}ms`;
        burst.append(particle);
      }

      // Modal fields paint in the top layer, so their particles must render inside the dialog.
      (field.closest("dialog[open]") ?? document.body).append(burst);
      overlay = burst;
      cleanupTimer = window.setTimeout(clearParticles, 640);
    }

    function onFocus(event: FocusEvent) {
      stop();
      const field = event.target;
      if (field instanceof HTMLElement && field.matches(fields)) {
        frame = window.requestAnimationFrame(() => showParticles(field));
      }
    }

    document.addEventListener("focusin", onFocus, true);
    document.addEventListener("focusout", stop, true);
    window.addEventListener("scroll", clearParticles, { capture: true, passive: true });
    window.addEventListener("resize", stop);
    reducedMotion.addEventListener("change", stop);
    forcedColors.addEventListener("change", stop);

    return () => {
      document.removeEventListener("focusin", onFocus, true);
      document.removeEventListener("focusout", stop, true);
      window.removeEventListener("scroll", clearParticles, true);
      window.removeEventListener("resize", stop);
      reducedMotion.removeEventListener("change", stop);
      forcedColors.removeEventListener("change", stop);
      stop();
    };
  }, []);

  return null;
}
