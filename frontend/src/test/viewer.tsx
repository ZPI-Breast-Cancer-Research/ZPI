import { forwardRef, useImperativeHandle } from "react";

import { SegExportError, type SegExportProblem } from "../viewer/segExport";

// what the next exportSeg does; a test sets it and puts it back
export const viewerControls: { exportFails: SegExportProblem | null } = { exportFails: null };

// stands in for the Cornerstone viewer, which needs WebGL; a click is one brush stroke
const Viewer = forwardRef<unknown, { onEdit?: () => void }>(function Viewer({ onEdit }, ref) {
  useImperativeHandle(ref, () => ({
    undo: () => undefined,
    restoreModel: () => undefined,
    resetWindow: () => undefined,
    interpolate: async () => false,
    restoreSlice: () => false,
    goToSlice: () => undefined,
    getPatch: () => null,
    applyPatch: () => false,
    exportSeg: () => {
      if (viewerControls.exportFails) throw new SegExportError(viewerControls.exportFails);
      return new Blob(["DICM"], { type: "application/dicom" });
    },
  }));
  return (
    <button type="button" onClick={onEdit}>
      brush stroke
    </button>
  );
});

export default Viewer;
