import type { Types } from "@cornerstonejs/core";

import { maskLesions } from "./maskTools";

// The mask turned into the volume the 3D view draws: cut out around the lesions and softened.

// empty voxels around the mask, so its surface closes
export const MARGIN = 4;
// values from here up are drawn solid
export const SOLID = 150;

// passes of the 3-voxel average along the finest axis; coarser axes get fewer, see smooth()
const PASSES = 2;

// softens the steps between voxels: every value averaged with its neighbours, along each axis in turn.
// The softening is the same in millimetres on every axis: MRI slices are often a few times thicker
// than a pixel, and the same number of passes along them would smear a small lesion across slices.
// A drawn voxel stays solid, so a single dot of the brush still shows.
export function smooth(mask: Uint8Array, dims: Types.Point3, spacing: Types.Point3): Uint8Array {
  const finest = Math.min(...spacing);
  const strides = [1, dims[0], dims[0] * dims[1]];
  let data = Float32Array.from(mask);
  for (let axis = 0; axis < 3; axis++) {
    // each pass spreads the mask by (2/3)·spacing² (variance), so fewer passes along thicker axes
    const passes = Math.round(PASSES * (finest / spacing[axis]) ** 2);
    const stride = strides[axis];
    for (let pass = 0; pass < passes; pass++) {
      const before = data;
      data = new Float32Array(before.length);
      for (let n = 0; n < before.length; n++) {
        // neighbours along this axis only, without wrapping into the next row or slice
        const i = Math.floor(n / stride) % dims[axis];
        const prev = i > 0 ? before[n - stride] : before[n];
        const next = i < dims[axis] - 1 ? before[n + stride] : before[n];
        data[n] = (prev + before[n] + next) / 3;
      }
    }
  }
  return Uint8Array.from(data, (value, n) => (mask[n] ? Math.max(value, SOLID) : value));
}

// only the part of the labelmap that holds the mask, with a margin: a few thousand voxels instead
// of the whole study; `from` may lie outside the study, those voxels stay empty
export function cropMask(labelmap: Types.IImageVolume) {
  const boxes = maskLesions(labelmap).map((lesion) => lesion.box);
  if (!boxes.length) return null;
  const from = [0, 1, 2].map((a) => Math.min(...boxes.map(([min]) => min[a])) - MARGIN) as Types.Point3;
  const size = [0, 1, 2].map((a) => Math.max(...boxes.map(([, max]) => max[a])) + MARGIN + 1 - from[a]) as Types.Point3;
  const data = labelmap.voxelManager!.getCompleteScalarDataArray!();
  const [nx, ny, nz] = labelmap.dimensions;
  const voxels = new Uint8Array(size[0] * size[1] * size[2]);
  let count = 0;
  for (let n = 0; n < voxels.length; n++) {
    const x = from[0] + (n % size[0]);
    const y = from[1] + (Math.floor(n / size[0]) % size[1]);
    const z = from[2] + Math.floor(n / (size[0] * size[1]));
    const inside = x >= 0 && y >= 0 && z >= 0 && x < nx && y < ny && z < nz;
    if (inside && data[x + nx * (y + ny * z)]) {
      voxels[n] = 255;
      count++;
    }
  }
  // what is drawn, in cm³ (= ml): the worker measures the same voxels
  const volumeMl = (count * labelmap.spacing[0] * labelmap.spacing[1] * labelmap.spacing[2]) / 1000;
  return { from, size, voxels, volumeMl };
}

// the body outline is drawn from a coarse copy of the series: enough to show where the lesion lies
const OUTLINE_SIDE = 96;

// Otsu's threshold: the value that splits the values into two groups as different as possible
// (here air and tissue); null when they are all the same
export function otsu(values: ArrayLike<number>): number | null {
  let min = Infinity;
  let max = -Infinity;
  for (let n = 0; n < values.length; n++) {
    min = Math.min(min, values[n]);
    max = Math.max(max, values[n]);
  }
  if (!(max > min)) return null;
  const bins = new Float64Array(256);
  const bin = (v: number) => Math.min(255, Math.floor(((v - min) / (max - min)) * 256));
  for (let n = 0; n < values.length; n++) bins[bin(values[n])]++;
  let total = 0;
  for (let b = 0; b < 256; b++) total += b * bins[b];
  let below = 0;
  let belowSum = 0;
  let best = -1;
  let split = 0;
  for (let b = 0; b < 255; b++) {
    below += bins[b];
    belowSum += b * bins[b];
    const above = values.length - below;
    if (!below || !above) continue;
    const between = below * above * (belowSum / below - (total - belowSum) / above) ** 2;
    if (between > best) {
      best = between;
      split = b;
    }
  }
  // the value at the upper edge of the last bin that is still air
  return min + ((split + 1) / 256) * (max - min);
}

// The skin of the body in the series, as a thin shell around it, on a coarse grid (`step` voxels of
// the series per voxel). Air is what touches the edge of the image; holes inside the body (lungs,
// dark fat) are body, so they draw no shells of their own.
export function bodyOutline(image: Types.IImageVolume) {
  const [nx, ny, nz] = image.dimensions;
  const step = Math.max(1, Math.ceil(Math.max(nx, ny, nz) / OUTLINE_SIDE));
  const dims = [nx, ny, nz].map((n) => Math.ceil(n / step)) as Types.Point3;
  const [dx, dy, dz] = dims;
  const voxel = image.voxelManager!;
  const values = new Float32Array(dx * dy * dz);
  for (let k = 0, n = 0; k < dz; k++)
    for (let j = 0; j < dy; j++) for (let i = 0; i < dx; i++, n++) values[n] = Number(voxel.getAtIJK(i * step, j * step, k * step)) || 0;

  const threshold = otsu(values);
  if (threshold === null) return null;

  // air: below the threshold and reachable from the edge of the image
  const air = new Uint8Array(values.length);
  const stack: number[] = [];
  const visit = (i: number, j: number, k: number) => {
    const n = i + dx * (j + dy * k);
    if (!air[n] && values[n] < threshold) {
      air[n] = 1;
      stack.push(n);
    }
  };
  for (let k = 0; k < dz; k++)
    for (let j = 0; j < dy; j++)
      for (let i = 0; i < dx; i++) if (i === 0 || j === 0 || k === 0 || i === dx - 1 || j === dy - 1 || k === dz - 1) visit(i, j, k);
  while (stack.length) {
    const n = stack.pop()!;
    const i = n % dx;
    const j = Math.floor(n / dx) % dy;
    const k = Math.floor(n / (dx * dy));
    if (i > 0) visit(i - 1, j, k);
    if (i < dx - 1) visit(i + 1, j, k);
    if (j > 0) visit(i, j - 1, k);
    if (j < dy - 1) visit(i, j + 1, k);
    if (k > 0) visit(i, j, k - 1);
    if (k < dz - 1) visit(i, j, k + 1);
  }

  // the shell: body voxels next to air
  const shell = new Uint8Array(values.length);
  let any = false;
  for (let k = 0, n = 0; k < dz; k++)
    for (let j = 0; j < dy; j++)
      for (let i = 0; i < dx; i++, n++) {
        if (air[n]) continue;
        const touches =
          (i > 0 && air[n - 1]) ||
          (i < dx - 1 && air[n + 1]) ||
          (j > 0 && air[n - dx]) ||
          (j < dy - 1 && air[n + dx]) ||
          (k > 0 && air[n - dx * dy]) ||
          (k < dz - 1 && air[n + dx * dy]);
        if (touches) {
          shell[n] = 255;
          any = true;
        }
      }
  if (!any) return null;
  const spacing = image.spacing.map((s) => s * step) as Types.Point3;
  return { dims, spacing, step, voxels: smooth(shell, dims, spacing) };
}
