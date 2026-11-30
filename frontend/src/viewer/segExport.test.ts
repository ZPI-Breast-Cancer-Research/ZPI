import type { Types } from "@cornerstonejs/core";
import dcmjs from "dcmjs";
import { describe, expect, it } from "vitest";

import { exportSeg, SegExportError } from "./segExport";

const STUDY = "1.2.826.0.1.3680043.8.498.1";
const SERIES = "1.2.826.0.1.3680043.8.498.2";
const FRAME_OF_REFERENCE = "1.2.826.0.1.3680043.8.498.3";
const MR_IMAGE = "1.2.840.10008.5.1.4.1.1.4";
const [NX, NY, NZ] = [6, 5, 4];
const SPACING = [0.7, 0.7, 2];
const ORIGIN = [-100, -80, -30];

type Voxel = [number, number, number];

// a labelmap on the grid of the images below: voxel (i, j, k) is pixel (column i, row j) of image k
function labelmap(filled: Voxel[]) {
  const data = new Uint8Array(NX * NY * NZ);
  for (const [i, j, k] of filled) data[i + j * NX + k * NX * NY] = 1;
  const volume = {
    dimensions: [NX, NY, NZ],
    direction: [1, 0, 0, 0, 1, 0, 0, 0, 1],
    imageData: { worldToIndex: (p: number[]) => p.map((v, a) => (v - ORIGIN[a]) / SPACING[a]) },
    voxelManager: { getCompleteScalarDataArray: () => data },
  };
  return volume as unknown as Types.IImageVolume;
}

const sop = (k: number) => `${SERIES}.${k + 1}`;

// the header of image k, as dicom-image-loader would give it after naturalizing
function header(k: number) {
  return {
    SOPClassUID: MR_IMAGE,
    SOPInstanceUID: sop(k),
    StudyInstanceUID: STUDY,
    SeriesInstanceUID: SERIES,
    FrameOfReferenceUID: FRAME_OF_REFERENCE,
    Modality: "MR",
    PatientID: "TEST",
    PatientName: "TEST",
    StudyDate: "20260101",
    StudyTime: "120000",
    Rows: NY,
    Columns: NX,
    PixelSpacing: [SPACING[1], SPACING[0]],
    SliceThickness: SPACING[2],
    ImageOrientationPatient: [1, 0, 0, 0, 1, 0],
    ImagePositionPatient: [ORIGIN[0], ORIGIN[1], ORIGIN[2] + k * SPACING[2]],
    BitsAllocated: 16,
    BitsStored: 16,
    HighBit: 15,
    PixelRepresentation: 0,
    SamplesPerPixel: 1,
    PhotometricInterpretation: "MONOCHROME2",
  };
}

// the images in a shuffled order, as they may come from DICOMweb
const IMAGE_IDS = [2, 0, 3, 1].map((k) => `image-${k}`);
const instance = (imageId: string) => header(Number(imageId.split("-")[1]));

// the parts of the naturalized SEG the tests read; dcmjs gives a one-item sequence as the item itself
type OneOrMore<T> = T | T[];
interface FrameGroup {
  DerivationImageSequence: { SourceImageSequence: { ReferencedSOPInstanceUID: string; SpatialLocationsPreserved?: string } };
}
interface Code {
  CodeValue: string;
}
interface ReadSeg {
  [key: string]: unknown;
  PixelData: OneOrMore<ArrayBuffer>;
  PerFrameFunctionalGroupsSequence: OneOrMore<FrameGroup>;
  SharedFunctionalGroupsSequence: { PixelMeasuresSequence: { PixelSpacing: (string | number)[]; SpacingBetweenSlices: string | number } };
  SegmentSequence: OneOrMore<{ SegmentLabel: string; SegmentAlgorithmType: string; SegmentedPropertyTypeCodeSequence: Code }>;
  ReferencedSeriesSequence: { SeriesInstanceUID: string };
}
const all = <T,>(value: OneOrMore<T>): T[] => (Array.isArray(value) ? value : [value]);

function readBack(buffer: ArrayBuffer) {
  const { dict } = dcmjs.data.DicomMessage.readFile(buffer);
  const seg = dcmjs.data.DicomMetaDictionary.naturalizeDataset(dict) as unknown as ReadSeg;
  const frames: Record<string, Uint8Array> = {};
  const bits = new Uint8Array(all(seg.PixelData)[0]);
  all(seg.PerFrameFunctionalGroupsSequence).forEach((group, f) => {
    const uid = group.DerivationImageSequence.SourceImageSequence.ReferencedSOPInstanceUID;
    const pixels = new Uint8Array(NX * NY);
    for (let p = 0; p < pixels.length; p++) {
      const bit = f * NX * NY + p;
      pixels[p] = (bits[bit >> 3] >> (bit & 7)) & 1;
    }
    frames[uid] = pixels;
  });
  return { seg, frames };
}

describe("exportSeg", () => {
  // asymmetric in every axis, so a mirrored or shifted layer shows
  const filled: Voxel[] = [
    [1, 1, 0],
    [2, 1, 0],
    [4, 3, 2],
    [0, 4, 3],
  ];

  it("writes one frame per image holding the mask, each on the image it names", () => {
    const { seg, frames } = readBack(exportSeg(labelmap(filled), IMAGE_IDS, instance));

    expect(Object.keys(frames).sort()).toEqual([sop(0), sop(2), sop(3)].sort());
    for (const [k, uid] of [0, 2, 3].map((k) => [k, sop(k)] as const)) {
      const expected = new Uint8Array(NX * NY);
      for (const [i, j, kk] of filled) if (kk === k) expected[i + j * NX] = 1;
      expect(Array.from(frames[uid])).toEqual(Array.from(expected));
    }
    expect(Number(seg.NumberOfFrames)).toBe(3);
  });

  it("belongs to the study and the pre series, in the images' frame of reference", () => {
    const { seg } = readBack(exportSeg(labelmap(filled), IMAGE_IDS, instance));

    expect(seg.Modality).toBe("SEG");
    expect(seg.SegmentationType).toBe("BINARY");
    expect(seg.StudyInstanceUID).toBe(STUDY);
    expect(seg.FrameOfReferenceUID).toBe(FRAME_OF_REFERENCE);
    expect(seg.ReferencedSeriesSequence.SeriesInstanceUID).toBe(SERIES);
    expect(seg.SeriesInstanceUID).not.toBe(SERIES);
    expect(seg.SeriesDescription).toBe("MARIA approved segmentation");
  });

  it("has what the worker's reader (highdicom) needs to place the frames", () => {
    const { seg } = readBack(exportSeg(labelmap(filled), IMAGE_IDS, instance));
    const measures = seg.SharedFunctionalGroupsSequence.PixelMeasuresSequence;
    const groups = all(seg.PerFrameFunctionalGroupsSequence);

    expect(measures.PixelSpacing.map(Number)).toEqual([SPACING[1], SPACING[0]]);
    expect(Number(measures.SpacingBetweenSlices)).toBeCloseTo(SPACING[2]);
    expect(groups.every((g) => g.DerivationImageSequence.SourceImageSequence.SpatialLocationsPreserved === "YES")).toBe(true);
  });

  it("describes the segment like the worker does for an approved mask", () => {
    const { seg } = readBack(exportSeg(labelmap(filled), IMAGE_IDS, instance));
    const [segment] = all(seg.SegmentSequence);

    expect(segment.SegmentLabel).toBe("Corrected Breast Lesion");
    expect(segment.SegmentAlgorithmType).toBe("MANUAL");
    expect(segment.SegmentedPropertyTypeCodeSequence.CodeValue).toBe("108369006");
  });

  it("refuses an empty mask", () => {
    expect(() => exportSeg(labelmap([]), IMAGE_IDS, instance)).toThrow(SegExportError);
    expect(() => exportSeg(labelmap([]), IMAGE_IDS, instance)).toThrow("empty");
  });

  it("refuses images that are not on the labelmap's grid", () => {
    const shifted = (imageId: string) => ({ ...instance(imageId), ImagePositionPatient: [ORIGIN[0] + 0.35, ORIGIN[1], ORIGIN[2]] });

    expect(() => exportSeg(labelmap(filled), IMAGE_IDS, shifted)).toThrow("off the labelmap grid");
  });

  it("refuses to export without the pre images", () => {
    expect(() => exportSeg(labelmap(filled), [], instance)).toThrow("no-reference");
  });
});
