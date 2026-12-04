import type { Types } from "@cornerstonejs/core";
import { describe, expect, it } from "vitest";

import { ISO } from "./maskMesh";
import { bodyOutline, cropLesion, MARGIN, otsu, passesFor, smooth, SOLID, voxelsMl } from "./maskSolid";

type Point = [number, number, number];

// a labelmap on a plain grid, as maskTools.test.ts builds it
function labelmap(dims: Point, filled: Point[] = [], spacing: Point = [1, 1, 1]) {
  const data = new Uint8Array(dims[0] * dims[1] * dims[2]);
  for (const [i, j, k] of filled) data[i + j * dims[0] + k * dims[0] * dims[1]] = 1;
  return {
    dimensions: dims,
    spacing,
    direction: [1, 0, 0, 0, 1, 0, 0, 0, 1],
    imageData: { indexToWorld: (ijk: number[]) => ijk },
    voxelManager: { getCompleteScalarDataArray: () => data },
  } as unknown as Types.IImageVolume;
}

const at = (dims: Point, [i, j, k]: Point) => i + j * dims[0] + k * dims[0] * dims[1];

describe("cropLesion", () => {
  const lesion = (dims: Point, voxels: Point[]) => {
    const indices = voxels.map((v) => at(dims, v));
    const min = [0, 1, 2].map((a) => Math.min(...voxels.map((v) => v[a]))) as Point;
    const max = [0, 1, 2].map((a) => Math.max(...voxels.map((v) => v[a]))) as Point;
    return { box: [min, max] as [Point, Point], voxels: indices };
  };

  it("cuts out the lesion with a margin of empty voxels", () => {
    const dims: Point = [20, 20, 20];
    const crop = cropLesion(labelmap(dims), lesion(dims, [[5, 6, 7]]));
    const side = 2 * MARGIN + 1;

    expect(crop.from).toEqual([5 - MARGIN, 6 - MARGIN, 7 - MARGIN]);
    expect(crop.size).toEqual([side, side, side]);
    expect(crop.voxels[at(crop.size, [MARGIN, MARGIN, MARGIN])]).toBe(255);
    expect(crop.voxels.filter(Boolean)).toHaveLength(1);
  });

  it("keeps the margin empty where it reaches past the edge of the study", () => {
    const dims: Point = [10, 10, 10];
    const crop = cropLesion(labelmap(dims), lesion(dims, [[0, 0, 0], [1, 0, 0]]));

    expect(crop.from).toEqual([-MARGIN, -MARGIN, -MARGIN]);
    expect(crop.voxels[at(crop.size, [MARGIN, MARGIN, MARGIN])]).toBe(255);
    expect(crop.voxels[at(crop.size, [MARGIN + 1, MARGIN, MARGIN])]).toBe(255);
    expect(crop.voxels.filter(Boolean)).toHaveLength(2);
  });

  it("takes only the voxels of that lesion, not others inside its box", () => {
    const dims: Point = [10, 10, 10];
    const crop = cropLesion(labelmap(dims, [[2, 2, 2], [4, 4, 4], [3, 3, 3]]), lesion(dims, [[2, 2, 2], [4, 4, 4]]));

    expect(crop.voxels.filter(Boolean)).toHaveLength(2);
    expect(crop.voxels[at(crop.size, [MARGIN + 1, MARGIN + 1, MARGIN + 1])]).toBe(0);
  });
});

describe("voxelsMl", () => {
  it("measures voxels in cm³", () => {
    // 4 voxels of 0.5 × 0.5 × 2 mm = 2 mm³
    expect(voxelsMl(labelmap([10, 10, 10], [], [0.5, 0.5, 2]), 4)).toBeCloseTo(0.002);
  });
});

describe("passesFor", () => {
  it("turns a softening in mm into passes along the finest axis", () => {
    // 1.5 mm on 0.74 mm pixels: 1.5² / (2/3 · 0.74²) ≈ 6.2
    expect(passesFor(1.5, [0.74, 0.74, 1])).toBe(6);
    expect(passesFor(0.1, [1, 1, 1])).toBe(1);
  });
});

describe("smooth", () => {
  const dims: Point = [9, 9, 9];
  const centre: Point = [4, 4, 4];
  const dot = () => {
    const mask = new Uint8Array(9 * 9 * 9);
    mask[at(dims, centre)] = 255;
    return mask;
  };

  it("leaves a drawn voxel solid and softens around it the same way on every axis of an even grid", () => {
    const out = smooth(dot(), dims, [1, 1, 1]);

    expect(out[at(dims, centre)]).toBeGreaterThanOrEqual(SOLID);
    const x = out[at(dims, [5, 4, 4])];
    expect(x).toBeGreaterThan(0);
    expect(out[at(dims, [4, 5, 4])]).toBe(x);
    expect(out[at(dims, [4, 4, 5])]).toBe(x);
  });

  it("does not smear a lesion across thick slices", () => {
    // MRI: 0.7 mm pixels, 3 mm slices
    const out = smooth(dot(), dims, [0.7, 0.7, 3]);

    expect(out[at(dims, [5, 4, 4])]).toBeGreaterThan(0);
    expect(out[at(dims, [4, 4, 5])]).toBe(0);
    expect(out[at(dims, [4, 4, 3])]).toBe(0);
  });

  it("does not leak from the end of a row into the next one", () => {
    const mask = new Uint8Array(9 * 9 * 9);
    mask[at(dims, [8, 3, 4])] = 255;
    const out = smooth(mask, dims, [1, 1, 1]);

    expect(out[at(dims, [7, 3, 4])]).toBeGreaterThan(0);
    expect(out[at(dims, [0, 4, 4])]).toBe(0);
  });

  it("keeps an empty mask empty", () => {
    expect(smooth(new Uint8Array(27), [3, 3, 3], [1, 1, 1]).some(Boolean)).toBe(false);
  });

  it("lets a strand one voxel thin fade when drawn voxels are not kept", () => {
    const soft = smooth(dot(), dims, [1, 1, 1], { passes: 3, keepDrawn: false });
    expect(soft[at(dims, centre)]).toBeLessThan(ISO);
  });

  it("still keeps a drawn voxel solid by default", () => {
    expect(smooth(dot(), dims, [1, 1, 1], { passes: 3 })[at(dims, centre)]).toBeGreaterThanOrEqual(SOLID);
  });
});

describe("otsu", () => {
  it("splits air from tissue", () => {
    const threshold = otsu([0, 2, 1, 0, 98, 100, 101, 99])!;
    expect(threshold).toBeGreaterThan(2);
    expect(threshold).toBeLessThan(98);
  });

  it("has nothing to split in an even image", () => {
    expect(otsu([5, 5, 5])).toBeNull();
  });
});

describe("bodyOutline", () => {
  // a ball of tissue (100) in air (0), with a dark hole inside, like a lung
  function series(dims: Point, radius: number, hole: number, spacing: Point = [1, 1, 1]) {
    const c = dims.map((d) => (d - 1) / 2);
    const value = (i: number, j: number, k: number) => {
      const r = Math.hypot(i - c[0], j - c[1], k - c[2]);
      return r <= hole ? 0 : r <= radius ? 100 : 0;
    };
    return {
      dimensions: dims,
      spacing,
      voxelManager: { getAtIJK: value },
    } as unknown as Types.IImageVolume;
  }

  it("draws the skin and leaves the dark inside of the body empty", () => {
    const dims: Point = [21, 21, 21];
    const outline = bodyOutline(series(dims, 7, 3))!;

    expect(outline.step).toBe(1);
    expect(outline.voxels[at(dims, [10, 10, 17])]).toBeGreaterThanOrEqual(SOLID); // on the skin
    expect(outline.voxels[at(dims, [10, 10, 10])]).toBe(0); // the hole inside
    expect(outline.voxels[at(dims, [10, 10, 13])]).toBe(0); // the hole's edge draws no shell
    expect(outline.voxels[at(dims, [0, 0, 0])]).toBe(0); // the air
  });

  it("works on a coarse copy of a big series, with the spacing to match", () => {
    const outline = bodyOutline(series([200, 40, 40], 15, 0, [0.7, 0.7, 2]))!;

    expect(outline.step).toBe(3);
    expect(outline.dims).toEqual([67, 14, 14]);
    expect(outline.spacing.map((s) => +s.toFixed(2))).toEqual([2.1, 2.1, 6]);
  });

  it("has no outline when the series is all one value", () => {
    expect(bodyOutline(series([5, 5, 5], 0, 0))).toBeNull();
  });
});
