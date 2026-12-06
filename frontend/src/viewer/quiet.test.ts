import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { afterQuiet } from "./quiet";

describe("afterQuiet", () => {
  // the last input is kept between tests, so every test starts an hour later
  let now = Date.now();

  beforeEach(() => {
    now += 3_600_000;
    vi.useFakeTimers({ now });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("runs once the time has passed without input", () => {
    const run = vi.fn();
    afterQuiet(run, 200);

    vi.advanceTimersByTime(199);
    expect(run).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(run).toHaveBeenCalledOnce();
  });

  it("waits while the doctor drags, then runs after a quiet moment", () => {
    const run = vi.fn();
    afterQuiet(run, 200);

    for (let n = 0; n < 5; n++) {
      vi.advanceTimersByTime(100);
      window.dispatchEvent(new MouseEvent("pointermove", { buttons: 1 }));
    }
    expect(run).not.toHaveBeenCalled();
    vi.advanceTimersByTime(200);
    expect(run).toHaveBeenCalledOnce();
  });

  it("a mouse passing by without a button does not hold it back", () => {
    const run = vi.fn();
    afterQuiet(run, 200);

    vi.advanceTimersByTime(150);
    window.dispatchEvent(new MouseEvent("pointermove", { buttons: 0 }));
    vi.advanceTimersByTime(50);
    expect(run).toHaveBeenCalledOnce();
  });

  it("a key or the wheel counts as input", () => {
    const run = vi.fn();
    afterQuiet(run, 200);

    vi.advanceTimersByTime(150);
    window.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowUp" }));
    vi.advanceTimersByTime(100);
    window.dispatchEvent(new WheelEvent("wheel"));
    vi.advanceTimersByTime(150);
    expect(run).not.toHaveBeenCalled();
    vi.advanceTimersByTime(50);
    expect(run).toHaveBeenCalledOnce();
  });

  it("can be cancelled", () => {
    const run = vi.fn();
    const cancel = afterQuiet(run, 200);

    vi.advanceTimersByTime(100);
    cancel();
    vi.advanceTimersByTime(500);
    expect(run).not.toHaveBeenCalled();
  });
});
