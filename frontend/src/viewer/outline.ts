// The mask on one slice as lines over the image: smooth off the brush, its voxel edges while painting.
// Display only: the labelmap, its SEG and its measurements stay as they are.

export type Point2 = [number, number];
export type Loop = Point2[];

// Marching squares cases: corners top-left 1, top-right 2, bottom-right 4, bottom-left 8; edges T, R, B, L.
// The two saddles (5, 10) keep diagonal voxels apart.
const SEGMENTS: [Edge, Edge][][] = [
  [],
  [["L", "T"]],
  [["T", "R"]],
  [["L", "R"]],
  [["R", "B"]],
  [["L", "T"], ["R", "B"]],
  [["T", "B"]],
  [["L", "B"]],
  [["B", "L"]],
  [["T", "B"]],
  [["T", "R"], ["B", "L"]],
  [["R", "B"]],
  [["L", "R"]],
  [["T", "R"]],
  [["L", "T"]],
  [],
];
type Edge = "T" | "R" | "B" | "L";

// the middle of a cell's edge, doubled so it stays an integer: the cell's top-left voxel is (x, y)
function edgePoint(edge: Edge, x: number, y: number): Point2 {
  switch (edge) {
    case "T":
      return [2 * x + 1, 2 * y];
    case "R":
      return [2 * x + 2, 2 * y + 1];
    case "B":
      return [2 * x + 1, 2 * y + 2];
    case "L":
      return [2 * x, 2 * y + 1];
  }
}

/**
 * Closed lines between filled and empty voxels of a w × h slice (row-major, filled when > 0), in voxel
 * coordinates: voxel (x, y) is centred on (x, y), so a line runs half a voxel outside the filled ones.
 * Every edge midpoint on a line belongs to exactly two segments, so the segments join into loops.
 */
export function maskLoops(grid: ArrayLike<number>, w: number, h: number): Loop[] {
  const at = (x: number, y: number) => (x >= 0 && y >= 0 && x < w && y < h && grid[y * w + x] > 0 ? 1 : 0);
  // doubled coordinates go from -2 to 2w, -2 to 2h
  const key = (p: Point2) => (p[1] + 2) * (2 * w + 4) + (p[0] + 2);
  const links = new Map<number, number[]>();
  const points = new Map<number, Point2>();
  const link = (a: Point2, b: Point2) => {
    for (const [from, to] of [
      [a, b],
      [b, a],
    ]) {
      const k = key(from);
      points.set(k, from);
      const list = links.get(k);
      if (list) list.push(key(to));
      else links.set(k, [key(to)]);
    }
  };
  // one ring of cells outside the slice closes lines that touch its border
  for (let y = -1; y < h; y++) {
    for (let x = -1; x < w; x++) {
      const index = at(x, y) | (at(x + 1, y) << 1) | (at(x + 1, y + 1) << 2) | (at(x, y + 1) << 3);
      for (const [a, b] of SEGMENTS[index]) link(edgePoint(a, x, y), edgePoint(b, x, y));
    }
  }

  const loops: Loop[] = [];
  const seen = new Set<number>();
  for (const start of links.keys()) {
    if (seen.has(start)) continue;
    const loop: Loop = [];
    let previous = -1;
    let current = start;
    while (!seen.has(current)) {
      seen.add(current);
      const [x, y] = points.get(current)!;
      loop.push([x / 2, y / 2]);
      const [a, b] = links.get(current)!;
      const next = a !== previous ? a : b;
      previous = current;
      current = next;
    }
    loops.push(loop);
  }
  return loops;
}

/** Chaikin's corner cutting on a closed line: every pass replaces each side by its middle half. */
export function smoothLoop(loop: Loop, passes = 3): Loop {
  let out = loop;
  for (let pass = 0; pass < passes; pass++) {
    const next: Loop = [];
    for (let i = 0; i < out.length; i++) {
      const [ax, ay] = out[i];
      const [bx, by] = out[(i + 1) % out.length];
      next.push([0.75 * ax + 0.25 * bx, 0.75 * ay + 0.25 * by], [0.25 * ax + 0.75 * bx, 0.25 * ay + 0.75 * by]);
    }
    out = next;
  }
  return out;
}

/** Reads voxel (i, j, k) of a volume; filled when > 0. */
export type VoxelAt = (i: number, j: number, k: number) => number;

/** A reader over one flat array, x fastest, then y, then z. */
export const flatVoxels =
  (data: ArrayLike<number>, dims: readonly number[]): VoxelAt =>
  (i, j, k) =>
    data[i + j * dims[0] + k * dims[0] * dims[1]];

/** A line between two points of a volume, as voxel indices (i, j, k). */
export type Segment = [[number, number, number], [number, number, number]];

// the box around the filled voxels of one layer as a 2D grid, so a small lesion costs little on a big volume
function layerGrid(at: VoxelAt, dims: readonly number[], axis: number, layer: number) {
  const [u, v] = [0, 1, 2].filter((a) => a !== axis);
  const ijk = [0, 0, 0];
  ijk[axis] = layer;
  const read = (a: number, b: number) => {
    ijk[u] = a;
    ijk[v] = b;
    return at(ijk[0], ijk[1], ijk[2]);
  };
  let [minU, minV, maxU, maxV] = [Infinity, Infinity, -1, -1];
  for (let b = 0; b < dims[v]; b++) {
    for (let a = 0; a < dims[u]; a++) {
      if (read(a, b) > 0) {
        if (a < minU) minU = a;
        if (a > maxU) maxU = a;
        if (b < minV) minV = b;
        if (b > maxV) maxV = b;
      }
    }
  }
  if (maxU < 0) return null;
  const w = maxU - minU + 1;
  const h = maxV - minV + 1;
  const grid = new Uint8Array(w * h);
  for (let b = 0; b < h; b++) {
    for (let a = 0; a < w; a++) grid[b * w + a] = read(a + minU, b + minV) > 0 ? 1 : 0;
  }
  // a point of the grid back to voxel indices on the layer
  const toVolume = ([a, b]: Point2): [number, number, number] => {
    const out: [number, number, number] = [0, 0, 0];
    out[axis] = layer;
    out[u] = a + minU;
    out[v] = b + minV;
    return out;
  };
  return { grid, w, h, toVolume };
}

/** The smooth lines of one voxel layer, as voxel indices (i, j, k). */
export function layerLoops(at: VoxelAt, dims: readonly number[], axis: number, layer: number, passes = 3): [number, number, number][][] {
  const found = layerGrid(at, dims, axis, layer);
  if (!found) return [];
  return maskLoops(found.grid, found.w, found.h).map((loop) => smoothLoop(loop, passes).map(found.toVolume));
}

/**
 * The edges between filled and empty voxels of a w × h slice, as the brush sees them: straight runs along
 * the voxel borders, in the same coordinates as maskLoops (a border runs half a voxel from a centre).
 */
export function voxelEdges(grid: ArrayLike<number>, w: number, h: number): [Point2, Point2][] {
  const at = (x: number, y: number) => x >= 0 && y >= 0 && x < w && y < h && grid[y * w + x] > 0;
  const edges: [Point2, Point2][] = [];
  // one pass per side of a voxel: rows for top and bottom, columns for left and right
  for (const [dx, dy] of [
    [0, -1],
    [0, 1],
    [-1, 0],
    [1, 0],
  ]) {
    const rows = dx === 0;
    const outer = rows ? h : w;
    const inner = rows ? w : h;
    for (let o = 0; o < outer; o++) {
      let start = -1;
      for (let n = 0; n <= inner; n++) {
        const [x, y] = rows ? [n, o] : [o, n];
        const border = n < inner && at(x, y) && !at(x + dx, y + dy);
        if (border && start < 0) start = n;
        if (!border && start >= 0) {
          const side = o + (rows ? dy : dx) / 2;
          edges.push(rows ? [[start - 0.5, side], [n - 0.5, side]] : [[side, start - 0.5], [side, n - 0.5]]);
          start = -1;
        }
      }
    }
  }
  return edges;
}

/** The voxel edges of one layer, as voxel indices (i, j, k). */
export function layerEdges(at: VoxelAt, dims: readonly number[], axis: number, layer: number): Segment[] {
  const found = layerGrid(at, dims, axis, layer);
  if (!found) return [];
  return voxelEdges(found.grid, found.w, found.h).map(([a, b]) => [found.toVolume(a), found.toVolume(b)]);
}
