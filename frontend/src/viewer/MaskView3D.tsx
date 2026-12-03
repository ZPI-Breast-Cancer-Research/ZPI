import { cache, Enums, eventTarget, utilities as csUtils, volumeLoader, type Types } from "@cornerstonejs/core";
import { Enums as ToolEnums, ToolGroupManager, TrackballRotateTool, ZoomTool } from "@cornerstonejs/tools";
import vtkOrientationMarkerWidget from "@kitware/vtk.js/Interaction/Widgets/OrientationMarkerWidget";
import vtkAnnotatedCubeActor from "@kitware/vtk.js/Rendering/Core/AnnotatedCubeActor";
import { useEffect, useId, useRef, useState } from "react";

import { t } from "../i18n";
import { ENGINE_ID, getEngine } from "./cornerstone";
import { formatDecimal } from "../format";
import { bodyOutline, cropMask, smooth, SOLID } from "./maskSolid";

function solidVolume(labelmap: Types.IImageVolume, volumeId: string) {
  const crop = cropMask(labelmap);
  if (!crop) return null;
  const volume = volumeLoader.createLocalVolume(volumeId, {
    metadata: labelmap.metadata,
    dimensions: crop.size,
    spacing: labelmap.spacing,
    origin: csUtils.transformIndexToWorld(labelmap.imageData!, crop.from),
    direction: labelmap.direction,
    scalarData: smooth(crop.voxels, crop.size, labelmap.spacing),
  });
  return { volume, volumeMl: crop.volumeMl };
}

// the skin around the lesion, from the series on screen; null when it can't be told from the air
function outlineVolume(image: Types.IImageVolume, volumeId: string) {
  const outline = bodyOutline(image);
  if (!outline) return null;
  return volumeLoader.createLocalVolume(volumeId, {
    metadata: image.metadata,
    dimensions: outline.dims,
    spacing: outline.spacing,
    origin: image.origin,
    direction: image.direction,
    scalarData: outline.voxels,
  });
}

// how a volume looks: one colour, solid from SOLID up, `alpha` at most
function paint(volumeActor: Types.VolumeActor, color: Types.Color, alpha: number, sampleDistance: number) {
  const look = volumeActor.getProperty();
  const [r, g, b] = color.map((c) => c / 255);
  const tint = look.getRGBTransferFunction(0);
  tint.removeAllPoints();
  tint.addRGBPoint(0, r, g, b);
  tint.addRGBPoint(255, r, g, b);
  const opacity = look.getScalarOpacity(0);
  opacity.removeAllPoints();
  opacity.addPoint(SOLID - 60, 0);
  opacity.addPoint(SOLID, alpha);
  look.setInterpolationTypeToLinear();
  look.setShade(true);
  look.setAmbient(0.15);
  look.setDiffuse(0.75);
  look.setSpecular(0.05);
  volumeActor.getMapper()?.setSampleDistance(sampleDistance);
}

const SKIN: Types.Color = [200, 200, 200, 255];
// the skin is a faint veil: the lesion inside stays in sight
const SKIN_ALPHA = 0.12;

// a cube in the corner that turns with the solid; its faces are the patient's sides as DICOM names
// them (L/R, A/P, S/I), the legend below says them in Polish
function orientationCube(viewport: Types.IVolumeViewport, viewportId: string) {
  const cube = vtkAnnotatedCubeActor.newInstance();
  cube.setDefaultStyle({ fontStyle: "bold", fontFamily: "Arial", fontColor: "black", faceColor: "#d9d9d9", edgeThickness: 0.08, edgeColor: "black", resolution: 400 });
  cube.setXPlusFaceProperty({ text: "L", faceRotation: 90 });
  cube.setXMinusFaceProperty({ text: "R", faceRotation: 270 });
  cube.setYPlusFaceProperty({ text: "P", faceRotation: 180 });
  cube.setYMinusFaceProperty({ text: "A" });
  cube.setZPlusFaceProperty({ text: "S" });
  cube.setZMinusFaceProperty({ text: "I" });
  const renderWindow = viewport.getRenderingEngine().getOffscreenMultiRenderWindow(viewportId).getRenderWindow();
  const widget = vtkOrientationMarkerWidget.newInstance({ actor: cube, interactor: renderWindow.getInteractor(), parentRenderer: viewport.getRenderer() });
  widget.setEnabled(true);
  widget.setViewportCorner(vtkOrientationMarkerWidget.Corners.BOTTOM_RIGHT);
  widget.setViewportSize(0.15);
  widget.setMinPixelSize(70);
  widget.setMaxPixelSize(140);
  widget.updateMarkerOrientation();
  return () => {
    widget.setEnabled(false);
    widget.delete();
    cube.delete();
  };
}

interface Props {
  // the labelmap the slices show
  maskId: string;
  // the series on screen, for the outline of the body; without it there is no outline to switch on
  imageId?: string | null;
  color: Types.Color;
}

// the mask as a solid: drag rotates, the wheel zooms
// TODO: first simple version; the model's own mask and the image around the lesion are not here yet
export default function MaskView3D({ maskId, imageId = null, color }: Props) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const element = useRef<HTMLDivElement>(null);
  const [version, setVersion] = useState(0);
  // WebGL refused to draw it (no GPU, lost context); the slices still work
  const [failed, setFailed] = useState(false);
  // the outline of the body around the lesion, to see where in the breast it lies
  const [outline, setOutline] = useState(false);
  const [volumeMl, setVolumeMl] = useState<number | null>(null);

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
    const made = labelmap && solidVolume(labelmap, `solid-${csUtils.uuidv4()}`);
    if (!made) return;
    const solid = made.volume;
    const image = outline && imageId ? cache.getVolume(imageId) : undefined;
    const skin = image ? outlineVolume(image, `outline-${csUtils.uuidv4()}`) : null;
    setFailed(false);
    setVolumeMl(made.volumeMl);

    let gone = false;
    let enabled = false;
    let removeCube: (() => void) | null = null;
    const fail = (error: unknown) => {
      if (gone) return; // closed before it was drawn
      console.error("3D view of the mask failed", error);
      setFailed(true);
    };

    try {
      rendering.enableElement({
        viewportId,
        element: element.current!,
        type: Enums.ViewportType.VOLUME_3D,
        defaultOptions: { orientation: Enums.OrientationAxis.CORONAL, background: [0, 0, 0] },
      });
      enabled = true;
      const group = ToolGroupManager.createToolGroup(viewportId)!;
      for (const { toolName } of [TrackballRotateTool, ZoomTool]) group.addTool(toolName);
      group.addViewport(viewportId, ENGINE_ID);
      group.setToolActive(TrackballRotateTool.toolName, { bindings: [{ mouseButton: ToolEnums.MouseBindings.Primary }] });
      group.setToolActive(ZoomTool.toolName, { bindings: [{ mouseButton: ToolEnums.MouseBindings.Secondary }, { mouseButton: ToolEnums.MouseBindings.Wheel }] });

      const viewport = rendering.getViewport(viewportId) as Types.IVolumeViewport;
      viewport
        .setVolumes([
          { volumeId: solid.volumeId, callback: ({ volumeActor }) => paint(volumeActor, color, 1, Math.min(...solid.spacing) / 4) },
          ...(skin ? [{ volumeId: skin.volumeId, callback: ({ volumeActor }: { volumeActor: Types.VolumeActor }) => paint(volumeActor, SKIN, SKIN_ALPHA, Math.min(...skin.spacing) / 2) }] : []),
        ])
        .then(() => {
          if (gone) return;
          viewport.resetCamera();
          removeCube = orientationCube(viewport, viewportId);
          viewport.render();
        })
        .catch(fail);
    } catch (error) {
      fail(error);
    }

    return () => {
      gone = true;
      removeCube?.();
      ToolGroupManager.destroyToolGroup(viewportId);
      if (enabled) {
        rendering.disableElement(viewportId);
        // the slices share its canvas and come back shifted until drawn again
        rendering.render();
      }
      for (const volume of skin ? [solid, skin] : [solid]) {
        cache.removeVolumeLoadObject(volume.volumeId);
        for (const id of volume.imageIds) if (cache.getImageLoadObject(id)) cache.removeImageLoadObject(id);
      }
    };
  }, [maskId, imageId, outline, color, uid, version]);

  return (
    <div className="viewer__solid">
      <div ref={element} className="viewer__solid-view" role="img" aria-label={t("viewer.solid")} />
      {failed ? (
        <div className="viewer__status" role="alert">
          <b>{t("viewer.solid.failed")}</b>
          {t("viewer.solid.failedHelp")}
        </div>
      ) : (
        <>
          <div className="viewer__solid-bar">
            {volumeMl !== null && <span>{t("viewer.solid.volume", { volume: formatDecimal(volumeMl) })}</span>}
            {imageId && (
              <label>
                <input type="checkbox" checked={outline} onChange={(event) => setOutline(event.target.checked)} />
                {t("viewer.solid.outline")}
              </label>
            )}
          </div>
          <p className="viewer__legend">{t("viewer.solid.legend")}</p>
        </>
      )}
    </div>
  );
}
