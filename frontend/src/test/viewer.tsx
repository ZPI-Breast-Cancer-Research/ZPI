import { forwardRef } from "react";

// stands in for the Cornerstone viewer, which needs WebGL; a click is one brush stroke
const Viewer = forwardRef<unknown, { onEdit?: () => void; editable?: boolean }>(function Viewer({ onEdit, editable = true }) {
  return (
    <button type="button" disabled={!editable} onClick={onEdit}>
      brush stroke
    </button>
  );
});

export default Viewer;
