import type { Types } from "@cornerstonejs/core";
import { describe, expect, it } from "vitest";

import { maskSurface, toWorld } from "./maskMesh";
import { smooth } from "./maskSolid";

type Point = [number, number, number];

const IDENTITY = [1, 0, 0, 0, 1, 0, 0, 0, 1];

// a ball of `radius` mm drawn on a grid of `size` voxels, as the mask of one lesion
function ball(size: Point, spacing: Point, radius: number) {
  const mask = new Uint8Array(size[0] * size[1] * size[2]);
  const centre = size.map((n, a) => ((n - 1) / 2) * spacing[a]);
  for (let k = 0, n = 0; k < size[2]; k++)
    for (let j = 0; j < size[1]; j++)
      for (let i = 0; i < size[0]; i++, n++) {
        const d = Math.hypot(i * spacing[0] - centre[0], j * spacing[1] - centre[1], k * spacing[2] - centre[2]);
        if (d <= radius) mask[n] = 255;
      }
  return smooth(mask, size as Types.Point3, spacing as Types.Point3);
}

const extent = (bounds: number[]) => [0, 1, 2].map((a) => bounds[2 * a + 1] - bounds[2 * a]);

describe("toWorld", () => {
  it("moves the grid to the origin along the labelmap's axes", () => {
    const points = [1, 2, 3];
    // i along -x, j along y, k along z
    toWorld(points, [10, 20, 30], [-1, 0, 0, 0, 1, 0, 0, 0, 1]);
    expect(points).toEqual([9, 22, 33]);
  });
});

describe("maskSurface", () => {
  it("has no surface for an empty mask", () => {
    expect(maskSurface(new Uint8Array(8 * 8 * 8), [8, 8, 8], [1, 1, 1], [0, 0, 0], IDENTITY)).toBeNull();
  });

  it("wraps a ball without shrinking it", () => {
    const surface = maskSurface(ball([25, 25, 25], [1, 1, 1], 8), [25, 25, 25], [1, 1, 1], [0, 0, 0], IDENTITY)!;

    expect(surface.getNumberOfPolys()).toBeGreaterThan(100);
    // a ball 16 mm across, give or take one voxel
    for (const side of extent(surface.getBounds())) expect(Math.abs(side - 17)).toBeLessThan(1.5);
    expect(surface.getPointData().getNormals()).toBeTruthy();
  });

  it("keeps a ball round on thick slices", () => {
    // 0.7 mm pixels and 2 mm slices, as in breast MRI
    const spacing: Point = [0.7, 0.7, 2];
    const size: Point = [35, 35, 13];
    const [x, y, z] = extent(maskSurface(ball(size, spacing, 8), size, spacing, [0, 0, 0], IDENTITY)!.getBounds());

    expect(Math.abs(x - y)).toBeLessThan(1);
    expect(Math.abs(z - x)).toBeLessThan(2.5);
  });

  it("puts the surface where the lesion is in the patient", () => {
    const size: Point = [25, 25, 25];
    const bounds = maskSurface(ball(size, [1, 1, 1], 8), size, [1, 1, 1], [100, -50, 7], [-1, 0, 0, 0, 1, 0, 0, 0, 1])!.getBounds();
    const centre = [0, 1, 2].map((a) => (bounds[2 * a] + bounds[2 * a + 1]) / 2);

    // the middle of the grid, 12 voxels from its corner, with i running along -x
    expect(centre[0]).toBeCloseTo(100 - 12, 0);
    expect(centre[1]).toBeCloseTo(-50 + 12, 0);
    expect(centre[2]).toBeCloseTo(7 + 12, 0);
  });
});
