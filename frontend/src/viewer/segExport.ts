import { adaptersSEG } from "@cornerstonejs/adapters";
import { Enums, type Types } from "@cornerstonejs/core";
import dcmjs from "dcmjs";

/**
 * The corrected mask as a DICOM SEG for the API (ADR 0004).
 *
 * The labelmap lies on the grid of the `pre` phase: its layer k is the k-th image of that phase. The SEG
 * gets one frame per image of `pre` that holds part of the mask, and every frame names the SOP instance
 * it belongs to, which is how the worker reads it back (get_pixels_by_source_instance). Segment codes and
 * series description match the SEG the worker writes for an approved mask (convert_nifti_to_dicom_seg).
 */

type Dataset = Record<string, unknown>;

export type SegExportProblem = "empty" | "no-reference" | "geometry";

export class SegExportError extends Error {
  constructor(readonly kind: SegExportProblem, detail?: string) {
    super(detail ?? kind);
  }
}

// as in workers/segmentation/conversion.py (APPROVED_SEG_SERIES_DESCRIPTION, segment description)
const SERIES_DESCRIPTION = "MARIA approved segmentation";
const SEGMENT = {
  SegmentNumber: 1,
  SegmentLabel: "Corrected Breast Lesion",
  SegmentAlgorithmType: "MANUAL",
  SegmentedPropertyCategoryCodeSequence: { CodeValue: "49755003", CodingSchemeDesignator: "SCT", CodeMeaning: "Morphologically Altered Structure" },
  SegmentedPropertyTypeCodeSequence: { CodeValue: "108369006", CodingSchemeDesignator: "SCT", CodeMeaning: "Tumor" },
};
// how far a voxel centre may be from an image's pixel grid, in voxels
const GRID_TOLERANCE = 0.01;

const { STUDY_DATA, SERIES_DATA, IMAGE_DATA } = Enums.MetadataModules;

const dot = (a: number[], b: number[]) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
const cross = (a: number[], b: number[]) => [a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0]];
const numbers = (value: unknown) => (Array.isArray(value) ? value.map(Number) : String(value ?? "").split("\\").map(Number));

/**
 * @param labelmap the mask, on the grid of the images below
 * @param imageIds the images of the `pre` phase the labelmap was made from
 * @param instance the DICOM header of an image as a naturalized dataset (StudyInstanceUID, ...)
 */
export function exportSeg(
  labelmap: Types.IImageVolume,
  imageIds: string[],
  instance: (imageId: string) => Dataset,
  options: { softwareVersion?: string } = {},
): ArrayBuffer {
  if (!imageIds.length) throw new SegExportError("no-reference");
  const datasets = imageIds.map((imageId) => ({ imageId, dataset: instance(imageId) }));
  if (datasets.some(({ dataset }) => Number(dataset.NumberOfFrames ?? 1) > 1)) {
    throw new SegExportError("geometry", "multi-frame source images are not supported");
  }

  // dcmjs puts the images in this order (SEGImageNormalizer: distance along the first image's normal,
  // largest first) and numbers the frames by it, so the layers are picked in the same order
  const first = datasets[0].dataset;
  const orientation = numbers(first.ImageOrientationPatient);
  const [row, column] = [orientation.slice(0, 3), orientation.slice(3, 6)];
  const axis = cross(row, column);
  const origin = numbers(first.ImagePositionPatient);
  const distance = (dataset: Dataset) => dot(numbers(dataset.ImagePositionPatient).map((v, a) => v - origin[a]), axis);
  const sorted = [...datasets].sort((a, b) => distance(b.dataset) - distance(a.dataset));

  const [nx, ny, nz] = labelmap.dimensions;
  const direction = Array.from(labelmap.direction);
  // the labelmap's i and j run along the images' rows and columns, so a layer is an image's pixels as they are
  if (dot(direction.slice(0, 3), row) < 0.999 || dot(direction.slice(3, 6), column) < 0.999) {
    throw new SegExportError("geometry", "the labelmap is not laid out like the images");
  }
  const scalars = labelmap.voxelManager!.getCompleteScalarDataArray!() as ArrayLike<number>;

  const labelmaps2D: ({ segmentsOnLabelmap: number[]; pixelData: Uint8Array; rows: number; columns: number } | undefined)[] = [];
  sorted.forEach(({ dataset }, frame) => {
    if (Number(dataset.Rows) !== ny || Number(dataset.Columns) !== nx) {
      throw new SegExportError("geometry", `image ${String(dataset.SOPInstanceUID)} is ${String(dataset.Columns)}×${String(dataset.Rows)}`);
    }
    // the first pixel of the image is voxel (0, 0, k) of the labelmap
    const exact = Array.from(labelmap.imageData!.worldToIndex(numbers(dataset.ImagePositionPatient) as Types.Point3));
    const [i, j, k] = exact.map(Math.round);
    if (i !== 0 || j !== 0 || k < 0 || k >= nz || exact.some((v, a) => Math.abs(v - [i, j, k][a]) > GRID_TOLERANCE)) {
      throw new SegExportError("geometry", `image ${String(dataset.SOPInstanceUID)} is off the labelmap grid`);
    }
    const layer = new Uint8Array(nx * ny);
    let filled = false;
    for (let p = 0, v = k * nx * ny; p < layer.length; p++, v++) {
      if (scalars[v]) {
        layer[p] = 1;
        filled = true;
      }
    }
    if (filled) labelmaps2D[frame] = { segmentsOnLabelmap: [1], pixelData: layer, rows: ny, columns: nx };
  });
  if (!labelmaps2D.some(Boolean)) throw new SegExportError("empty");
  labelmaps2D.length = sorted.length;

  // the derivation copies the images' headers; their pixels are never written, so one blank frame serves all
  const blank = new Uint16Array(nx * ny);
  const images = sorted.map(({ imageId }) => ({ imageId, voxelManager: { getScalarData: () => blank } }));
  const byId = new Map(sorted.map(({ imageId, dataset }) => [imageId, dataset]));
  const metadata = {
    get: (type: string, imageId: string) => ([STUDY_DATA, SERIES_DATA, IMAGE_DATA] as string[]).includes(type) ? byId.get(imageId) : undefined,
  };

  const seg = adaptersSEG.Cornerstone3D.Segmentation.generateSegmentation(
    images,
    { labelmaps2D, metadata: [undefined, SEGMENT], segmentsOnLabelmap: [1] },
    metadata,
    {
      // binary: the worker combines the segments as 0/1 (an RLE SEG would be FRACTIONAL)
      rleEncode: false,
      SeriesDescription: SERIES_DESCRIPTION,
      SeriesNumber: "1001",
      Manufacturer: "MARIA Project",
      ManufacturerModelName: "MARIA viewer",
      SoftwareVersions: options.softwareVersion ?? "dev",
    },
  ) as { dataset: Dataset };
  // The adapter empties the shared pixel measures (_createMultiframeSegmentationFromReferencedImages);
  // highdicom, and so the worker, refuses a SEG without them. They are the images' own.
  const shared = seg.dataset.SharedFunctionalGroupsSequence as Dataset;
  const spacing = sorted.length > 1 ? Math.abs(distance(sorted[0].dataset) - distance(sorted[1].dataset)) : Number(first.SliceThickness ?? 1);
  shared.PixelMeasuresSequence = {
    PixelSpacing: numbers(first.PixelSpacing),
    SliceThickness: Number(first.SliceThickness ?? spacing),
    SpacingBetweenSlices: spacing,
  };
  // every frame is an image's own pixel grid (the labelmap lies on pre), which is what lets the worker
  // read the frames by source image; highdicom writes this flag, dcmjs does not
  const frames = seg.dataset.PerFrameFunctionalGroupsSequence;
  for (const group of (Array.isArray(frames) ? frames : [frames]) as { DerivationImageSequence: { SourceImageSequence: Dataset } }[]) {
    group.DerivationImageSequence.SourceImageSequence.SpatialLocationsPreserved = "YES";
  }
  // the bytes of the .dcm file; datasetToBlob would go through Node's Buffer, write() does not
  return dcmjs.data.datasetToDict(seg.dataset).write();
}

/** The DICOM header loaded with an image (dicom-image-loader keeps the DICOMweb JSON), naturalized. */
export function naturalizedHeader(json: Record<string, unknown> | undefined): Dataset {
  if (!json) throw new SegExportError("no-reference", "no DICOM header for an image of the pre phase");
  return dcmjs.data.DicomMetaDictionary.naturalizeDataset(json);
}
