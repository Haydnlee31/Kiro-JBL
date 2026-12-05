import type { OrbDrag } from "./orbBody";

// Drag Kiro to spin it. A drag only starts after a few pixels of travel, so a tap or press still reaches the glass
// (dent) and the call controls. Touch keeps vertical panning: the orb declares `touch-action: pan-y` in 3D mode,
// so a sideways swipe turns Kiro and an upward swipe still scrolls the conversation.
export function trackOrbSpin(root: HTMLElement, reduced: MediaQueryList) {
  const listeners = new AbortController();
  const options = { passive: true, signal: listeners.signal };
  const out: OrbDrag = { dragging: false, dx: 0, dy: 0 };
  const taken: OrbDrag = { dragging: false, dx: 0, dy: 0 };
  let pointer: number | null = null;
  let lastX = 0;
  let lastY = 0;
  let travel = 0;

  function end(event: PointerEvent) {
    if (event.pointerId !== pointer) return;
    pointer = null;
    out.dragging = false;
  }

  root.addEventListener("pointerdown", (event) => {
    if (reduced.matches || !event.isPrimary || event.button !== 0) return;
    pointer = event.pointerId;
    lastX = event.clientX;
    lastY = event.clientY;
    travel = 0;
  }, options);

  window.addEventListener("pointermove", (event) => {
    if (event.pointerId !== pointer) return;
    const dx = event.clientX - lastX;
    const dy = event.clientY - lastY;
    lastX = event.clientX;
    lastY = event.clientY;
    if (!out.dragging) {
      travel += Math.abs(dx) + Math.abs(dy);
      if (travel < 6) return;
      out.dragging = true;
      try { root.setPointerCapture(event.pointerId); } catch { /* the pointer already left */ }
    }
    // Dragging across the orb's full width turns it about half a revolution.
    const perPixel = 3.4 / Math.max(80, root.clientWidth);
    out.dx += dx * perPixel;
    out.dy += dy * perPixel * 0.5;
  }, options);

  window.addEventListener("pointerup", end, options);
  window.addEventListener("pointercancel", end, options);
  window.addEventListener("blur", () => { pointer = null; out.dragging = false; }, options);

  return {
    get dragging() { return out.dragging; },
    /** Returns the rotation dragged since the last call and resets it. */
    take(): OrbDrag {
      taken.dragging = out.dragging;
      taken.dx = out.dx;
      taken.dy = out.dy;
      out.dx = out.dy = 0;
      return taken;
    },
    dispose() { listeners.abort(); },
  };
}
