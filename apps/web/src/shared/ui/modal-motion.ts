type Corner = [horizontal: number, vertical: number];
type Corners = [Corner, Corner, Corner, Corner];

interface Shape {
  bounds: DOMRect;
  corners: Corners;
  fill: string;
}

function radiusInPixels(value: string, length: number): number {
  const radius = Number.parseFloat(value) || 0;
  return value.endsWith("%") ? (radius / 100) * length : radius;
}

function shapeOf(element: HTMLElement, style = getComputedStyle(element)): Shape {
  const bounds = element.getBoundingClientRect();
  const readCorner = (corner: string): Corner => {
    const [horizontal = "0", vertical = horizontal] = corner.split(" ");
    return [radiusInPixels(horizontal, bounds.width), radiusInPixels(vertical, bounds.height)];
  };
  const topLeft = readCorner(style.borderTopLeftRadius);
  const topRight = readCorner(style.borderTopRightRadius);
  const bottomRight = readCorner(style.borderBottomRightRadius);
  const bottomLeft = readCorner(style.borderBottomLeftRadius);
  // Match CSS's radius reduction when adjacent corners would overlap, including pill buttons.
  const radiusScale = bounds.width > 0 && bounds.height > 0 ? Math.min(
    1,
    bounds.width / (topLeft[0] + topRight[0]),
    bounds.width / (bottomLeft[0] + bottomRight[0]),
    bounds.height / (topLeft[1] + bottomLeft[1]),
    bounds.height / (topRight[1] + bottomRight[1]),
  ) : 1;
  const scaleCorner = ([x, y]: Corner): Corner => [x * radiusScale, y * radiusScale];
  return {
    bounds,
    corners: [scaleCorner(topLeft), scaleCorner(topRight), scaleCorner(bottomRight), scaleCorner(bottomLeft)],
    fill: style.backgroundColor,
  };
}

export function modalTriggerShape(trigger: HTMLButtonElement | null): Shape | null {
  if (!trigger?.isConnected) return null;
  const shape = shapeOf(trigger);
  const { bounds } = shape;
  return bounds.width > 0 && bounds.height > 0 &&
    bounds.right > 0 && bounds.bottom > 0 &&
    bounds.left < window.innerWidth && bounds.top < window.innerHeight
    ? shape
    : null;
}

export function canAnimateModal(dialog: HTMLDialogElement): boolean {
  return typeof dialog.animate === "function" &&
    document.documentElement.dataset.motion !== "reduced" &&
    !window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
}

const interpolate = (start: number, end: number, progress: number) =>
  start + (end - start) * progress;

function morphFrames(trigger: Shape, panel: Shape, closing: boolean): Keyframe[] {
  const { bounds: from } = trigger;
  const { bounds: to } = panel;
  const widthRatio = from.width / to.width;
  const heightRatio = from.height / to.height;

  // Compensate the corner radii for the changing horizontal and vertical scales.
  return [0, 0.25, 0.5, 0.75, 1].map((offset) => {
    const openness = closing ? 1 - offset : offset;
    const scaleX = interpolate(widthRatio, 1, openness);
    const scaleY = interpolate(heightRatio, 1, openness);
    const x = (from.left - to.left) * (1 - openness);
    const y = (from.top - to.top) * (1 - openness);
    const corners = ([0, 1, 2, 3] as const).map((index) => {
      const [startX, startY] = trigger.corners[index];
      const [endX, endY] = panel.corners[index];
      return [
        interpolate(startX, endX, openness) / scaleX,
        interpolate(startY, endY, openness) / scaleY,
      ];
    });
    const horizontal = corners.map(([radius]) => `${radius}px`).join(" ");
    const vertical = corners.map(([, radius]) => `${radius}px`).join(" ");

    return {
      offset,
      transform: `translate(${x}px, ${y}px) scale(${scaleX}, ${scaleY})`,
      transformOrigin: "0 0",
      borderRadius: `${horizontal} / ${vertical}`,
      ...(openness === 1 && { backgroundColor: panel.fill }),
      ...(openness === 0 && { backgroundColor: trigger.fill }),
    };
  });
}

export function animateModal(
  dialog: HTMLDialogElement,
  trigger: Shape | null,
  closing: boolean,
): [Animation, ...Animation[]] {
  const style = getComputedStyle(dialog);
  const panel = shapeOf(dialog, style);
  const durationToken = style.getPropertyValue(
    closing ? "--theme-transition-base" : "--theme-modal-expand-duration",
  ).trim();
  const duration = Number.parseFloat(durationToken) * (durationToken.endsWith("ms") ? 1 : 1000);
  const timing: KeyframeAnimationOptions = {
    duration: duration || (closing ? 220 : 280),
    easing: style.getPropertyValue("--theme-motion-ease").trim() || "ease-out",
    fill: "both",
  };

  if (!trigger || !panel.bounds.width || !panel.bounds.height) {
    const hidden = { opacity: 0, translate: style.getPropertyValue("--modal-reveal-offset").trim() || "0 0.5rem" };
    const visible = { opacity: 1, translate: "0 0" };
    return [dialog.animate(closing ? [visible, hidden] : [hidden, visible], timing)];
  }

  // Reveal the contents after the surface has expanded enough to read them.
  const contentFrames = closing
    ? [{ opacity: 1 }, { opacity: 0, offset: 0.35 }, { opacity: 0 }]
    : [{ opacity: 0 }, { opacity: 0, offset: 0.45 }, { opacity: 1 }];
  return [
    dialog.animate(morphFrames(trigger, panel, closing), timing),
    ...Array.from(dialog.children, (child) => child.animate(contentFrames, timing)),
  ];
}
