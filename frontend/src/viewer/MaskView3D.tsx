import { cache, Enums, eventTarget, utilities as csUtils, volumeLoader, type Types } from "@cornerstonejs/core";
import { Enums as ToolEnums, ToolGroupManager, TrackballRotateTool, ZoomTool } from "@cornerstonejs/tools";
import { useEffect, useId, useRef, useState } from "react";

import { t } from "../i18n";
import { ENGINE_ID, getEngine } from "./cornerstone";
import { maskLesions } from "./maskTools";

// empty voxels around the mask, so its surface closes
const MARGIN = 4;
// values from here up are drawn solid
const SOLID = 150;

// softens the steps between voxels: every value averaged with its neighbours, along each axis in turn;
// a drawn voxel stays solid, so a single dot of the brush still shows
function smooth(mask: Uint8Array, [nx, ny]: Types.Point3) {
  const data = mask.slice();
  for (const step of [1, nx, nx * ny, 1, nx, nx * ny]) {
    const before = data.slice();
    for (let n = step; n < data.length - step; n++) data[n] = (before[n - step] + before[n] + before[n + step]) / 3;
  }
  return data.map((value, n) => (mask[n] ? Math.max(value, SOLID) : value));
}

// only the part of the labelmap that holds the mask: a few thousand voxels instead of the whole study
function cropMask(labelmap: Types.IImageVolume, volumeId: string) {
  const boxes = maskLesions(labelmap).map((lesion) => lesion.box);
  if (!boxes.length) return null;
  const from = [0, 1, 2].map((a) => Math.min(...boxes.map(([min]) => min[a])) - MARGIN) as Types.Point3;
  const size = [0, 1, 2].map((a) => Math.max(...boxes.map(([, max]) => max[a])) + MARGIN + 1 - from[a]) as Types.Point3;
  const data = labelmap.voxelManager!.getCompleteScalarDataArray!();
  const [nx, ny, nz] = labelmap.dimensions;
  const scalarData = new Uint8Array(size[0] * size[1] * size[2]);
  for (let n = 0; n < scalarData.length; n++) {
    const x = from[0] + (n % size[0]);
    const y = from[1] + (Math.floor(n / size[0]) % size[1]);
    const z = from[2] + Math.floor(n / (size[0] * size[1]));
    const inside = x >= 0 && y >= 0 && z >= 0 && x < nx && y < ny && z < nz;
    if (inside && data[x + nx * (y + ny * z)]) scalarData[n] = 255;
  }
  return volumeLoader.createLocalVolume(volumeId, {
    metadata: labelmap.metadata,
    dimensions: size,
    spacing: labelmap.spacing,
    origin: csUtils.transformIndexToWorld(labelmap.imageData!, from),
    direction: labelmap.direction,
    scalarData: smooth(scalarData, size),
  });
}

interface Props {
  // the labelmap the slices show
  maskId: string;
  color: Types.Color;
}

// the mask as a solid: drag rotates, the wheel zooms
// TODO: first simple version; the model's own mask and the image around the lesion are not here yet
export default function MaskView3D({ maskId, color }: Props) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const element = useRef<HTMLDivElement>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    const onModified = (event: Event) => {
      if ((event as CustomEvent<{ segmentationId: string }>).detail.segmentationId === maskId) setVersion((n) => n + 1);
    };
    eventTarget.addEventListener(ToolEnums.Events.SEGMENTATION_DATA_MODIFIED, onModified);
    return () => eventTarget.removeEventListener(ToolEnums.Events.SEGMENTATION_DATA_MODIFIED, onModified);
  }, [maskId]);

  useEffect(() => {
    const labelmap = cache.getVolume(maskId);
    const rendering = getEngine();
    const viewportId = `solid-${uid}`;
    const solid = labelmap && cropMask(labelmap, `solid-${csUtils.uuidv4()}`);
    if (!solid) return;

    rendering.enableElement({
      viewportId,
      element: element.current!,
      type: Enums.ViewportType.VOLUME_3D,
      defaultOptions: { orientation: Enums.OrientationAxis.CORONAL, background: [0, 0, 0] },
    });
    const group = ToolGroupManager.createToolGroup(viewportId)!;
    for (const { toolName } of [TrackballRotateTool, ZoomTool]) group.addTool(toolName);
    group.addViewport(viewportId, ENGINE_ID);
    group.setToolActive(TrackballRotateTool.toolName, { bindings: [{ mouseButton: ToolEnums.MouseBindings.Primary }] });
    group.setToolActive(ZoomTool.toolName, { bindings: [{ mouseButton: ToolEnums.MouseBindings.Secondary }, { mouseButton: ToolEnums.MouseBindings.Wheel }] });

    let gone = false;
    const viewport = rendering.getViewport(viewportId) as Types.IVolumeViewport;
    viewport
      .setVolumes([
        {
          volumeId: solid.volumeId,
          callback: ({ volumeActor }) => {
            const look = volumeActor.getProperty();
            const [r, g, b] = color.map((c) => c / 255);
            const tint = look.getRGBTransferFunction(0);
            tint.removeAllPoints();
            tint.addRGBPoint(0, r, g, b);
            tint.addRGBPoint(255, r, g, b);
            const opacity = look.getScalarOpacity(0);
            opacity.removeAllPoints();
            opacity.addPoint(SOLID - 60, 0);
            opacity.addPoint(SOLID, 1);
            look.setInterpolationTypeToLinear();
            look.setShade(true);
            look.setAmbient(0.15);
            look.setDiffuse(0.75);
            look.setSpecular(0.05);
            volumeActor.getMapper()?.setSampleDistance(Math.min(...solid.spacing) / 4);
          },
        },
      ])
      .then(() => {
        if (gone) return;
        viewport.resetCamera();
        viewport.render();
      })
      .catch((error) => {
        // closed before it was drawn
        if (!gone) throw error;
      });

    return () => {
      gone = true;
      ToolGroupManager.destroyToolGroup(viewportId);
      rendering.disableElement(viewportId);
      // the slices share its canvas and come back shifted until drawn again
      rendering.render();
      cache.removeVolumeLoadObject(solid.volumeId);
      for (const imageId of solid.imageIds) if (cache.getImageLoadObject(imageId)) cache.removeImageLoadObject(imageId);
    };
  }, [maskId, color, uid, version]);

  return <div ref={element} className="viewer__solid" role="img" aria-label={t("viewer.solid")} />;
}
