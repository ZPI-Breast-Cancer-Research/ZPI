import { cache, Enums, eventTarget, utilities as csUtils, volumeLoader, type Types } from "@cornerstonejs/core";
import { Enums as ToolEnums, ToolGroupManager, TrackballRotateTool, ZoomTool } from "@cornerstonejs/tools";
import type vtkPolyData from "@kitware/vtk.js/Common/DataModel/PolyData";
import vtkOrientationMarkerWidget from "@kitware/vtk.js/Interaction/Widgets/OrientationMarkerWidget";
import vtkActor from "@kitware/vtk.js/Rendering/Core/Actor";
import vtkAnnotatedCubeActor from "@kitware/vtk.js/Rendering/Core/AnnotatedCubeActor";
import vtkMapper from "@kitware/vtk.js/Rendering/Core/Mapper";
import { useEffect, useId, useRef, useState } from "react";

import { t } from "../i18n";
import { ENGINE_ID, getEngine } from "./cornerstone";
import { formatDecimal } from "../format";
import { maskDiff, type MaskDiff } from "./maskDiff";
import { maskSurface, type MeshSmoothing } from "./maskMesh";
import { bodyOutline, cropLesion, passesFor, smooth, SOLID, voxelsMl } from "./maskSolid";
import { maskLesions } from "./maskTools";

// how much the main lesion is softened before its surface is made, in mm (standard deviation),
// and how its mesh is smoothed after; the volume shown is still counted from the voxels
const MAIN_SIGMA_MM = 1.5;
const MAIN_SMOOTHING: MeshSmoothing = { iterations: 30, passBand: 0.02 };

// the labelmap with other voxels in it (one part of the corrections), for the functions that read a labelmap
const withVoxels = (labelmap: Types.IImageVolume, voxels: Uint8Array): Types.IImageVolume =>
  Object.assign(Object.create(labelmap) as Types.IImageVolume, { voxelManager: { getCompleteScalarDataArray: () => voxels } });

// The lesions of the mask as surfaces, largest first: the largest is the lesion the measurements
// describe, the rest are drawn fainter so that stray spots of the model stand apart from it.
// `softenMain` off draws the largest as the others are: the thin layers a radiologist draws in or
// erases along the edge would melt away under the stronger softening.
function lesionSurfaces(labelmap: Types.IImageVolume, softenMain = true) {
  const lesions = maskLesions(labelmap).sort((a, b) => b.voxels.length - a.voxels.length);
  if (!lesions.length) return null;
  const surfaces: vtkPolyData[] = [];
  const { spacing, direction } = labelmap;
  lesions.forEach((lesion, n) => {
    const crop = cropLesion(labelmap, lesion);
    const origin = csUtils.transformIndexToWorld(labelmap.imageData!, crop.from);
    const surfaceOf = (field: Uint8Array, smoothing?: MeshSmoothing) => maskSurface(field, crop.size, spacing, origin, direction, smoothing);
    // the main lesion is softened more, and its strands one voxel thin let go: a model's mask is
    // ragged slice by slice, which drew it as spikes and shelves; one too small to survive that
    // (a dot of the brush) is drawn as the others are
    const surface =
      (n === 0 && softenMain && surfaceOf(smooth(crop.voxels, crop.size, spacing, { passes: passesFor(MAIN_SIGMA_MM, spacing), keepDrawn: false }), MAIN_SMOOTHING)) ||
      surfaceOf(smooth(crop.voxels, crop.size, spacing));
    if (surface) surfaces.push(surface);
  });
  return { surfaces };
}

// a surface with Phong shading: the specular highlight shows its shape as it turns
function surfaceActor(surface: vtkPolyData, color: Types.Color, opacity: number) {
  const mapper = vtkMapper.newInstance();
  mapper.setInputData(surface);
  mapper.setScalarVisibility(false);
  const actor = vtkActor.newInstance();
  actor.setMapper(mapper);
  const look = actor.getProperty();
  look.setColor(color[0] / 255, color[1] / 255, color[2] / 255);
  look.setOpacity(opacity);
  look.setInterpolationToPhong();
  // enough ambient light that the folds facing away from the light do not turn black
  look.setAmbient(0.3);
  look.setDiffuse(0.7);
  look.setSpecular(0.25);
  look.setSpecularPower(30);
  return actor;
}

// The view of the corrections: the model's mask that was left, faint, so that what the radiologist
// drew in (green, as an addition) and erased (red, as a removal) stands out in it. The colours are
// the app's own: --color-confirmed and --color-warning.
const ADDED: Types.Color = [127, 208, 180, 255];
const REMOVED: Types.Color = [255, 122, 94, 255];
const KEPT_ALPHA = 0.35;
const REMOVED_ALPHA = 0.45;

const rgb = (color: Types.Color) => `rgb(${color[0]}, ${color[1]}, ${color[2]})`;

type View3D = "whole" | "changes";

// the corrections as surfaces, each part in its colour
function correctionActors(labelmap: Types.IImageVolume, diff: MaskDiff, color: Types.Color) {
  const parts = [
    { voxels: diff.kept, color, alpha: KEPT_ALPHA, soften: true },
    { voxels: diff.added, color: ADDED, alpha: 1, soften: false },
    { voxels: diff.removed, color: REMOVED, alpha: REMOVED_ALPHA, soften: false },
  ];
  const surfaces: vtkPolyData[] = [];
  const actors: vtkActor[] = [];
  for (const part of parts) {
    const made = lesionSurfaces(withVoxels(labelmap, part.voxels), part.soften);
    for (const surface of made?.surfaces ?? []) {
      surfaces.push(surface);
      actors.push(surfaceActor(surface, part.color, part.alpha));
    }
  }
  return { surfaces, actors };
}

// the voxels of the mask in cm³
function maskMl(labelmap: Types.IImageVolume) {
  const data = labelmap.voxelManager!.getCompleteScalarDataArray!();
  let count = 0;
  for (let n = 0; n < data.length; n++) if (data[n]) count++;
  return voxelsMl(labelmap, count);
}

// the colour of the other lesions: the mask's colour, paler
const fainter = (color: Types.Color): Types.Color => [0, 1, 2].map((i) => Math.round(color[i] + (255 - color[i]) * SATELLITE_TINT)).concat(255) as Types.Color;
const SATELLITE_TINT = 0.45;
const SATELLITE_ALPHA = 0.5;

// The camera on the lesions, filling the view: with the body outline switched on, the view would
// otherwise take in the whole body and leave a small lesion as a dot. The fit is measured across
// the screen (along the camera's right and up), not through the depth, which is not seen.
function frameLesions(viewport: Types.IVolumeViewport, surfaces: vtkPolyData[]) {
  const all = surfaces.map((surface) => surface.getBounds());
  const low = [0, 1, 2].map((a) => Math.min(...all.map((b) => b[2 * a])));
  const high = [0, 1, 2].map((a) => Math.max(...all.map((b) => b[2 * a + 1])));
  const centre = [0, 1, 2].map((a) => (low[a] + high[a]) / 2) as Types.Point3;

  const { focalPoint, position, viewUp, viewPlaneNormal } = viewport.getCamera();
  const up = viewUp!;
  const normal = viewPlaneNormal!;
  const right = [up[1] * normal[2] - up[2] * normal[1], up[2] * normal[0] - up[0] * normal[2], up[0] * normal[1] - up[1] * normal[0]];
  // half the size of the box seen along one screen direction
  const half = (dir: number[]) => [0, 1, 2].reduce((sum, a) => sum + (Math.abs(dir[a]) * (high[a] - low[a])) / 2, 0);
  const canvas = viewport.canvas;
  const aspect = canvas.clientWidth / Math.max(canvas.clientHeight, 1) || 1;
  const parallelScale = Math.max(half(up), half(right) / aspect, 5) * 1.15;

  const shift = [0, 1, 2].map((a) => centre[a] - focalPoint![a]);
  viewport.setCamera({
    focalPoint: centre,
    position: position!.map((v, a) => v + shift[a]) as Types.Point3,
    parallelScale,
  });
  viewport.getRenderer().resetCameraClippingRange();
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
  // the model's own mask, voxel by voxel on the grid of the labelmap, for the view of the
  // corrections; without it that view is not offered
  modelVoxels?: (() => ArrayLike<number> | null) | null;
}

// the mask as a solid: drag rotates, the wheel zooms
// TODO: first simple version; the model's own mask and the image around the lesion are not here yet
export default function MaskView3D({ maskId, imageId = null, color, modelVoxels = null }: Props) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const element = useRef<HTMLDivElement>(null);
  const [version, setVersion] = useState(0);
  // WebGL refused to draw it (no GPU, lost context); the slices still work
  const [failed, setFailed] = useState(false);
  // the outline of the body around the lesion, to see where in the breast it lies
  const [outline, setOutline] = useState(false);
  const [volumeMl, setVolumeMl] = useState<number | null>(null);
  // the whole corrected mask in one colour, or what the radiologist drew in and erased
  const [view, setView] = useState<View3D>("whole");
  const [changes, setChanges] = useState<{ addedMl: number; removedMl: number } | null>(null);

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
    if (!labelmap) return;
    // only the counts are taken here; the surfaces of the corrections are made when they are shown
    const model = modelVoxels?.() ?? null;
    const diff = model ? maskDiff(labelmap.voxelManager!.getCompleteScalarDataArray!(), model) : null;
    setChanges(diff && { addedMl: voxelsMl(labelmap, diff.addedCount), removedMl: voxelsMl(labelmap, diff.removedCount) });
    setVolumeMl(maskMl(labelmap));
    const whole = () => {
      const made = lesionSurfaces(labelmap);
      return made && { surfaces: made.surfaces, actors: made.surfaces.map((surface, n) => (n === 0 ? surfaceActor(surface, color, 1) : surfaceActor(surface, fainter(color), SATELLITE_ALPHA))) };
    };
    const shown = view === "changes" && diff ? correctionActors(labelmap, diff, color) : whole();
    if (!shown || !shown.surfaces.length) return;
    const { actors, surfaces } = shown;
    const image = outline && imageId ? cache.getVolume(imageId) : undefined;
    const skin = image ? outlineVolume(image, `outline-${csUtils.uuidv4()}`) : null;
    setFailed(false);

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
      // one by one: addActors() would also restore a view reference, which needs a volume
      actors.forEach((actor, n) => viewport.addActor({ uid: `lesion-${n}`, actor }));
      const skinReady = skin
        ? // addVolumes(), unlike setVolumes(), hides a volume that does not ask to be seen
          viewport.addVolumes([{ volumeId: skin.volumeId, visibility: true, callback: ({ volumeActor }) => paint(volumeActor, SKIN, SKIN_ALPHA, Math.min(...skin.spacing) / 2) }])
        : Promise.resolve();
      skinReady
        .then(() => {
          if (gone) return;
          viewport.resetCamera();
          frameLesions(viewport, surfaces);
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
      for (const actor of actors) {
        actor.getMapper()?.delete();
        actor.delete();
      }
      if (skin) {
        cache.removeVolumeLoadObject(skin.volumeId);
        for (const id of skin.imageIds) if (cache.getImageLoadObject(id)) cache.removeImageLoadObject(id);
      }
    };
  }, [maskId, imageId, outline, color, uid, version, view, modelVoxels]);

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
            {changes && (
              <div className="segmented viewer__solid-views" role="radiogroup" aria-label={t("viewer.solid.view")}>
                {(["whole", "changes"] as View3D[]).map((option) => (
                  <button
                    key={option}
                    type="button"
                    role="radio"
                    aria-checked={view === option}
                    aria-pressed={view === option}
                    disabled={option === "changes" && !changes.addedMl && !changes.removedMl}
                    title={option === "changes" && !changes.addedMl && !changes.removedMl ? t("viewer.solid.noChanges") : undefined}
                    onClick={() => setView(option)}
                  >
                    {t(`viewer.solid.view.${option}`)}
                  </button>
                ))}
              </div>
            )}
            {view === "changes" && changes && (
              <ul className="viewer__solid-key">
                <li>
                  <i style={{ background: rgb(color), opacity: 0.6 }} />
                  {t("viewer.solid.kept")}
                </li>
                <li>
                  <i style={{ background: rgb(ADDED) }} />
                  {t("viewer.solid.added", { volume: formatDecimal(changes.addedMl) })}
                </li>
                <li>
                  <i style={{ background: rgb(REMOVED) }} />
                  {t("viewer.solid.removed", { volume: formatDecimal(changes.removedMl) })}
                </li>
              </ul>
            )}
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
