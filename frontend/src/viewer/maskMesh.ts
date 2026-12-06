import type { Types } from "@cornerstonejs/core";
import vtkDataArray from "@kitware/vtk.js/Common/Core/DataArray";
import vtkImageData from "@kitware/vtk.js/Common/DataModel/ImageData";
import type vtkPolyData from "@kitware/vtk.js/Common/DataModel/PolyData";
import vtkPolyDataNormals from "@kitware/vtk.js/Filters/Core/PolyDataNormals";
import vtkImageMarchingCubes from "@kitware/vtk.js/Filters/General/ImageMarchingCubes";
import vtkWindowedSincPolyDataFilter from "@kitware/vtk.js/Filters/General/WindowedSincPolyDataFilter";

// The mask as a surface (Marching Cubes, Lorensen & Cline 1987), as in the 3D reconstructions of
// breast MRI that draw the tumour as a mesh and the breast around it as a see-through veil.
//
// The steps between voxels are taken out twice: the voxels are first averaged with their
// neighbours (smooth() in maskSolid.ts), so the surface passes between them instead of along
// their faces, and the mesh is then smoothed with a windowed sinc filter (Taubin), which, unlike
// plain averaging of the vertices, does not shrink the lesion.

// half way between empty (0) and drawn (255): where the border between them was before smoothing.
// A drawn voxel stays at SOLID (150) or more after smooth(), so it is always inside the surface.
export const ISO = 128;

// passes of the windowed sinc filter, and its pass band (0–2): lower is smoother
export interface MeshSmoothing {
  iterations: number;
  passBand: number;
}
export const SMOOTHING: MeshSmoothing = { iterations: 20, passBand: 0.05 };

// voxel (i, j, k) at index*spacing in the cropped grid → patient coordinates (mm), along the
// labelmap's own axes: `direction` holds the i, j and k axes one after another, as in Cornerstone
export function toWorld(points: Float32Array | Float64Array | number[], origin: Types.Point3, direction: ArrayLike<number>) {
  for (let n = 0; n < points.length; n += 3) {
    const [a, b, c] = [points[n], points[n + 1], points[n + 2]];
    for (let axis = 0; axis < 3; axis++) {
      points[n + axis] = origin[axis] + a * direction[axis] + b * direction[3 + axis] + c * direction[6 + axis];
    }
  }
}

// the surface of a softened mask (values 0–255 on a grid of `size` voxels), or null when nothing
// reaches ISO; `origin` is the patient position of voxel (0, 0, 0) of the grid
export function maskSurface(
  field: Uint8Array,
  size: Types.Point3,
  spacing: Types.Point3,
  origin: Types.Point3,
  direction: ArrayLike<number>,
  smoothing: MeshSmoothing = SMOOTHING,
): vtkPolyData | null {
  const grid = vtkImageData.newInstance();
  grid.setDimensions(size);
  grid.setSpacing(spacing);
  grid.setOrigin([0, 0, 0]);
  grid.getPointData().setScalars(vtkDataArray.newInstance({ numberOfComponents: 1, values: field }));

  const contour = vtkImageMarchingCubes.newInstance({ contourValue: ISO, computeNormals: false, mergePoints: true });
  contour.setInputData(grid);
  const raw = contour.getOutputData();
  if (!raw.getNumberOfPoints()) return null;
  toWorld(raw.getPoints().getData() as Float32Array, origin, direction);
  raw.getPoints().modified();

  const smoother = vtkWindowedSincPolyDataFilter.newInstance({
    numberOfIterations: smoothing.iterations,
    passBand: smoothing.passBand,
    featureEdgeSmoothing: 0,
    boundarySmoothing: 1,
    nonManifoldSmoothing: 1,
    normalizeCoordinates: 1,
  });
  smoother.setInputData(raw);
  // normals per vertex: Phong shading instead of a flat facet per triangle
  const normals = vtkPolyDataNormals.newInstance({ computePointNormals: true });
  normals.setInputData(smoother.getOutputData());
  return normals.getOutputData();
}
