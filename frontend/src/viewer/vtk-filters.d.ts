// vtk.js ships these filters without type declarations; only what maskMesh.ts uses is described.
declare module "@kitware/vtk.js/Filters/General/ImageMarchingCubes" {
  import type vtkImageData from "@kitware/vtk.js/Common/DataModel/ImageData";
  import type vtkPolyData from "@kitware/vtk.js/Common/DataModel/PolyData";

  interface vtkImageMarchingCubes {
    setInputData(data: vtkImageData): void;
    getOutputData(): vtkPolyData;
    delete(): void;
  }
  const factory: {
    newInstance(values?: { contourValue?: number; computeNormals?: boolean; mergePoints?: boolean }): vtkImageMarchingCubes;
  };
  export default factory;
}

declare module "@kitware/vtk.js/Filters/General/WindowedSincPolyDataFilter" {
  import type vtkPolyData from "@kitware/vtk.js/Common/DataModel/PolyData";

  interface vtkWindowedSincPolyDataFilter {
    setInputData(data: vtkPolyData): void;
    getOutputData(): vtkPolyData;
    delete(): void;
  }
  const factory: {
    newInstance(values?: {
      numberOfIterations?: number;
      passBand?: number;
      featureEdgeSmoothing?: number;
      boundarySmoothing?: number;
      nonManifoldSmoothing?: number;
      normalizeCoordinates?: number;
    }): vtkWindowedSincPolyDataFilter;
  };
  export default factory;
}

declare module "@kitware/vtk.js/Filters/Core/PolyDataNormals" {
  import type vtkPolyData from "@kitware/vtk.js/Common/DataModel/PolyData";

  interface vtkPolyDataNormals {
    setInputData(data: vtkPolyData): void;
    getOutputData(): vtkPolyData;
    delete(): void;
  }
  const factory: {
    newInstance(values?: { computePointNormals?: boolean; computeCellNormals?: boolean }): vtkPolyDataNormals;
  };
  export default factory;
}
