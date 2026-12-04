import { describe, expect, it } from "vitest";

import { maskDiff } from "./maskDiff";

describe("maskDiff", () => {
  it("splits the voxels into kept, drawn in and erased", () => {
    const model = [1, 1, 0, 0, 1];
    const current = [1, 0, 1, 0, 1];
    const diff = maskDiff(current, model)!;

    expect(Array.from(diff.kept)).toEqual([1, 0, 0, 0, 1]);
    expect(Array.from(diff.added)).toEqual([0, 0, 1, 0, 0]);
    expect(Array.from(diff.removed)).toEqual([0, 1, 0, 0, 0]);
    expect(diff.addedCount).toBe(1);
    expect(diff.removedCount).toBe(1);
  });

  it("finds nothing to show for an untouched mask", () => {
    const diff = maskDiff([0, 1, 1], [0, 1, 1])!;
    expect(diff.addedCount + diff.removedCount).toBe(0);
  });

  it("does not compare masks on different grids", () => {
    expect(maskDiff([0, 1], [0, 1, 1])).toBeNull();
  });
});
