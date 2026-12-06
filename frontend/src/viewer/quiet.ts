// Heavy recounts of the mask wait for a quiet moment, so they never land in the middle of a drag.

// the last press, drag, wheel or key anywhere in the app; a mouse merely passing by does not count
let lastInput = 0;

function note(event: Event) {
  if (event.type === "pointermove" && !(event as PointerEvent).buttons) return;
  lastInput = Date.now();
}

for (const type of ["pointerdown", "pointermove", "wheel", "keydown"]) window.addEventListener(type, note, { capture: true, passive: true });

/** Runs `run` once there has been no input for `ms`; the returned function cancels it. */
export function afterQuiet(run: () => void, ms: number): () => void {
  let timer = 0;
  const check = () => {
    const wait = lastInput + ms - Date.now();
    if (wait > 0) timer = window.setTimeout(check, wait);
    else run();
  };
  timer = window.setTimeout(check, ms);
  return () => window.clearTimeout(timer);
}
