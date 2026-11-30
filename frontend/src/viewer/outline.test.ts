import { describe, expect, it } from "vitest";

import { layerLoops, maskLoops, smoothLoop, type Loop } from "./outline";

// a w × h slice with the given voxels (x, y) filled
function slice(w: number, h: number, filled: [number, number][]) {
  const grid = new Uint8Array(w * h);
  for (const [x, y] of filled) grid[y * w + x] = 1;
  return grid;
}

function bounds(loop: Loop) {
  const xs = loop.map((p) => p[0]);
  const ys = loop.map((p) => p[1]);
  return { minX: Math.min(...xs), maxX: Math.max(...xs), minY: Math.min(...ys), maxY: Math.max(...ys) };
}

// point in polygon by ray casting
function inside(loop: Loop, [x, y]: [number, number]) {
  let hit = false;
  for (let i = 0, j = loop.length - 1; i < loop.length; j = i++) {
    const [xi, yi] = loop[i];
    const [xj, yj] = loop[j];
    if (yi > y !== yj > y && x < ((xj - xi) * (y - yi)) / (yj - yi) + xi) hit = !hit;
  }
  return hit;
}

describe("maskLoops", () => {
  it("an empty slice has no lines", () => {
    expect(maskLoops(slice(4, 4, []), 4, 4)).toEqual([]);
  });

  it("a single voxel gets one closed line half a voxel around it", () => {
    const loops = maskLoops(slice(3, 3, [[1, 1]]), 3, 3);

    expect(loops).toHaveLength(1);
    expect(bounds(loops[0])).toEqual({ minX: 0.5, maxX: 1.5, minY: 0.5, maxY: 1.5 });
    expect(inside(loops[0], [1, 1])).toBe(true);
  });

  it("a block of voxels gets one line that holds all of them and nothing else", () => {
    const filled: [number, number][] = [];
    for (let x = 2; x <= 5; x++) for (let y = 1; y <= 3; y++) filled.push([x, y]);
    const [loop, ...rest] = maskLoops(slice(8, 6, filled), 8, 6);

    expect(rest).toEqual([]);
    expect(filled.every((p) => inside(loop, p))).toBe(true);
    expect(inside(loop, [1, 2])).toBe(false);
    expect(inside(loop, [6, 2])).toBe(false);
  });

  it("two separate lesions get a line each", () => {
    const loops = maskLoops(slice(8, 3, [[1, 1], [2, 1], [6, 1]]), 8, 3);

    expect(loops).toHaveLength(2);
  });

  it("a ring gets an outer and an inner line around its hole", () => {
    const ring: [number, number][] = [];
    for (let x = 1; x <= 3; x++) for (let y = 1; y <= 3; y++) if (x !== 2 || y !== 2) ring.push([x, y]);
    const loops = maskLoops(slice(5, 5, ring), 5, 5);

    // the hole is inside both lines, so filled even-odd it stays empty; the ring itself only in the outer one
    expect(loops).toHaveLength(2);
    expect(loops.filter((loop) => inside(loop, [2, 2]))).toHaveLength(2);
    expect(loops.filter((loop) => inside(loop, [1, 1]))).toHaveLength(1);
  });

  it("voxels on the border of the slice still get a closed line", () => {
    const loops = maskLoops(slice(2, 2, [[0, 0], [1, 0], [0, 1], [1, 1]]), 2, 2);

    expect(loops).toHaveLength(1);
    expect(bounds(loops[0])).toEqual({ minX: -0.5, maxX: 1.5, minY: -0.5, maxY: 1.5 });
  });
});

describe("smoothLoop", () => {
  const square: Loop = [
    [0, 0],
    [4, 0],
    [4, 4],
    [0, 4],
  ];

  it("cuts every corner, so the line gets more points and never leaves the original", () => {
    const smooth = smoothLoop(square, 2);

    expect(smooth).toHaveLength(16);
    expect(smooth.every(([x, y]) => x >= 0 && x <= 4 && y >= 0 && y <= 4)).toBe(true);
    expect(smooth.some(([x, y]) => (x === 0 || x === 4) && (y === 0 || y === 4))).toBe(false);
  });

  it("keeps the shape where it was", () => {
    const smooth = smoothLoop(square, 3);
    const cx = smooth.reduce((s, p) => s + p[0], 0) / smooth.length;
    const cy = smooth.reduce((s, p) => s + p[1], 0) / smooth.length;

    expect(cx).toBeCloseTo(2);
    expect(cy).toBeCloseTo(2);
  });
});

describe("layerLoops", () => {
  // a 6 × 5 × 4 volume, x fastest, with one voxel at (3, 2, 1)
  const dims = [6, 5, 4];
  const data = new Uint8Array(6 * 5 * 4);
  data[3 + 2 * 6 + 1 * 30] = 1;

  it("traces the layer on screen and gives voxel indices on that layer", () => {
    const loops = layerLoops(data, dims, 2, 1);

    expect(loops).toHaveLength(1);
    expect(loops[0].every(([, , k]) => k === 1)).toBe(true);
    const is = loops[0].map(([i]) => i);
    const js = loops[0].map(([, j]) => j);
    expect(Math.min(...is)).toBeGreaterThan(2.5);
    expect(Math.max(...is)).toBeLessThan(3.5);
    expect(Math.min(...js)).toBeGreaterThan(1.5);
    expect(Math.max(...js)).toBeLessThan(2.5);
  });

  it("works across the other axes too", () => {
    const sagittal = layerLoops(data, dims, 0, 3);
    const coronal = layerLoops(data, dims, 1, 2);

    expect(sagittal).toHaveLength(1);
    expect(sagittal[0].every(([i]) => i === 3)).toBe(true);
    expect(coronal).toHaveLength(1);
    expect(coronal[0].every(([, j]) => j === 2)).toBe(true);
  });

  it("a layer without the mask has no lines", () => {
    expect(layerLoops(data, dims, 2, 0)).toEqual([]);
  });
});
