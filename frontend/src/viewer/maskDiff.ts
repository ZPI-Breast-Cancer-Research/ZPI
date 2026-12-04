// The radiologist's corrections, voxel by voxel: what is left of the model's mask, what was drawn
// in and what was erased. The 3D view draws the three as surfaces of their own.

export interface MaskDiff {
  // in both masks
  kept: Uint8Array;
  // in the corrected mask only: drawn by the radiologist
  added: Uint8Array;
  // in the model's mask only: erased by the radiologist
  removed: Uint8Array;
  addedCount: number;
  removedCount: number;
}

// null when the two do not lie on one grid and cannot be compared
export function maskDiff(current: ArrayLike<number>, model: ArrayLike<number>): MaskDiff | null {
  if (current.length !== model.length) return null;
  const kept = new Uint8Array(current.length);
  const added = new Uint8Array(current.length);
  const removed = new Uint8Array(current.length);
  let addedCount = 0;
  let removedCount = 0;
  for (let n = 0; n < current.length; n++) {
    const now = current[n] !== 0;
    const before = model[n] !== 0;
    if (now && before) kept[n] = 1;
    else if (now) {
      added[n] = 1;
      addedCount++;
    } else if (before) {
      removed[n] = 1;
      removedCount++;
    }
  }
  return { kept, added, removed, addedCount, removedCount };
}
