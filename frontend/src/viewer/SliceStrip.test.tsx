import { render } from "@testing-library/react";
import { beforeAll, describe, expect, it } from "vitest";

import SliceStrip from "./SliceStrip";

// jsdom lays nothing out: the strip is 600 px high and measured at once
beforeAll(() => {
  Object.defineProperty(HTMLElement.prototype, "clientHeight", { configurable: true, get: () => 600 });
  globalThis.ResizeObserver = class {
    constructor(private readonly callback: ResizeObserverCallback) {}
    observe() {
      this.callback([], this as unknown as ResizeObserver);
    }
    unobserve() {}
    disconnect() {}
  };
});

function numberBox(count: number, current: number) {
  const { container, unmount } = render(
    <SliceStrip count={count} current={current} mask={new Set()} gaps={new Set()} edited={new Set()} big onPick={() => {}} />,
  );
  const rect = container.querySelector("rect")!;
  const box = { x: Number(rect.getAttribute("x")), width: Number(rect.getAttribute("width")) };
  unmount();
  return box;
}

describe("SliceStrip", () => {
  it("keeps the number of the slice inside the strip", () => {
    for (const [count, current] of [[10, 4], [64, 40], [160, 99], [160, 159]]) {
      const { x, width } = numberBox(count, current);
      expect(x + width).toBeLessThanOrEqual(66);
    }
  });

  it("leaves a short number where it was", () => {
    expect(numberBox(64, 40).x).toBe(36);
  });
});
