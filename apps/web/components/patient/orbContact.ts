import type { OrbContact } from "./orbMotion";

// Pointer input is decorative. Leave scrolling, zooming and the call controls
// to the browser, including the pointercancel it sends when a touch starts a pan.
export function trackOrbContact(root: HTMLElement, reduced: MediaQueryList) {
  const listeners = new AbortController();
  const passive = { passive: true, signal: listeners.signal };
  const hoverDevice = matchMedia("(any-hover: hover) and (any-pointer: fine)");
  const target: OrbContact = { x: 0, y: 0, hover: 0, press: 0 };
  const surface = { ...target };
  let pointer: number | null = null;
  let pressed = false;
  let pressVelocity = 0;

  function release() {
    pointer = null;
    pressed = false;
    target.hover = target.press = 0;
  }

  function position(event: PointerEvent) {
    const bounds = root.getBoundingClientRect();
    if (!bounds.width || !bounds.height) return release();
    const x = (event.clientX - bounds.left) / bounds.width * 2 - 1;
    const y = 1 - (event.clientY - bounds.top) / bounds.height * 2;
    const radius = Math.hypot(x, y);
    // Approach through the thin halo, then make full contact at the glass.
    target.hover = Math.min(1, Math.max(0, (.96 - radius) / .14));
    const scale = Math.min(1, .82 / (radius || 1));
    target.x = x * scale;
    target.y = y * scale;
    if (surface.hover < .01) {
      surface.x = target.x;
      surface.y = target.y;
    }
    const pressure = event.pointerType === "pen" ? .45 + .55 * event.pressure : 1;
    target.press = pressed ? target.hover * pressure : 0;
  }

  function move(event: PointerEvent) {
    if (reduced.matches || !event.isPrimary || (pointer !== null && event.pointerId !== pointer)) return;
    if (!pressed && (event.pointerType === "touch" || !hoverDevice.matches)) return;
    pointer = event.pointerId;
    position(event);
  }

  function down(event: PointerEvent) {
    if (reduced.matches || !event.isPrimary || event.button !== 0) return;
    pointer = event.pointerId;
    pressed = true;
    position(event);
  }

  function up(event: PointerEvent) {
    if (event.pointerId !== pointer) return;
    if (event.pointerType === "touch" || !hoverDevice.matches || !root.contains(event.target as Node)) return release();
    pressed = false;
    position(event);
  }

  function leave(event: PointerEvent) {
    if (event.pointerId === pointer) release();
  }

  function reset() {
    release();
    Object.assign(surface, target);
    pressVelocity = 0;
  }

  root.addEventListener("pointerenter", move, passive);
  root.addEventListener("pointermove", move, passive);
  root.addEventListener("pointerdown", down, passive);
  root.addEventListener("pointerleave", leave, passive);
  root.addEventListener("pointercancel", leave, passive);
  window.addEventListener("pointerup", up, passive);
  window.addEventListener("blur", reset, passive);
  document.addEventListener("scroll", (event) => {
    if (event.target instanceof Node && event.target.contains(root)) release();
  }, { ...passive, capture: true });
  document.addEventListener("visibilitychange", reset, passive);
  reduced.addEventListener("change", reset, { signal: listeners.signal });

  return {
    get moving() {
      return Math.abs(target.hover - surface.hover) + Math.abs(target.press - surface.press)
        + Math.abs(pressVelocity) * .025 + surface.hover * (Math.abs(target.x - surface.x) + Math.abs(target.y - surface.y)) > .006;
    },
    step(dt: number) {
      // Smooth the reflection; a critically damped spring lets a press reverse
      // from its current velocity when the fingertip lifts mid-compression.
      const aim = -Math.expm1(-dt / (pressed ? .028 : .052));
      surface.x += (target.x - surface.x) * aim;
      surface.y += (target.y - surface.y) * aim;
      surface.hover += (target.hover - surface.hover) * -Math.expm1(-dt / (target.hover ? .065 : .16));
      const rate = pressed ? 35 : 23;
      const displacement = surface.press - target.press;
      const carry = pressVelocity + rate * displacement;
      const decay = Math.exp(-rate * dt);
      surface.press = Math.max(0, Math.min(1, target.press + (displacement + carry * dt) * decay));
      pressVelocity = (pressVelocity - rate * carry * dt) * decay;
      return surface;
    },
    dispose() { listeners.abort(); },
  };
}
