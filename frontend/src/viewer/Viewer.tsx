import { cache, Enums, eventTarget, setVolumesForViewports, utilities as csUtils, volumeLoader, type Types } from "@cornerstonejs/core";
import { wadors } from "@cornerstonejs/dicom-image-loader";
import {
  BrushTool,
  Enums as ToolEnums,
  PanTool,
  ReferenceLinesTool,
  segmentation,
  ToolGroupManager,
  utilities as toolUtils,
  WindowLevelTool,
  ZoomTool,
} from "@cornerstonejs/tools";
import {
  forwardRef,
  useCallback,
  useEffect,
  useId,
  useImperativeHandle,
  useMemo,
  useRef,
  useState,
  type CSSProperties,
  type Dispatch,
  type PointerEvent,
  type SetStateAction,
} from "react";

import { formatOneDecimal } from "../format";
import { t } from "../i18n";
import { ENGINE_ID, getEngine, historyMemo } from "./cornerstone";
import { paintSeg } from "./dicomSeg";
import { DicomWebError, findSeries, segSourceImageIds, seriesImageIds } from "./dicomweb";
import type { Layout } from "./layout";
import MaskView3D from "./MaskView3D";
import { applyPatch, axisAlong, interpolateMask, labelmapLayers, maskExtent, maskLesions, maskPatch, restoreSlice, type Box, type Extent, type Lesion, type MaskPatch } from "./maskTools";
import { layerEdges, layerLoops, type VoxelAt } from "./outline";
import { afterQuiet } from "./quiet";
import { exportSeg, naturalizedHeader, SegExportError } from "./segExport";
import SliceStrip from "./SliceStrip";
import type { BrushShape, MaskState, Plane, Series, SegRef, Tool } from "./types";
import "./viewer.css";

const ERASER = "Eraser";
const THRESHOLD = "ThresholdBrush";
const STRATEGY: Record<BrushShape, Record<"brush" | "threshold" | "eraser", string>> = {
  circle: { brush: "FILL_INSIDE_CIRCLE", threshold: "THRESHOLD_INSIDE_CIRCLE", eraser: "ERASE_INSIDE_CIRCLE" },
  sphere: { brush: "FILL_INSIDE_SPHERE", threshold: "THRESHOLD_INSIDE_SPHERE", eraser: "ERASE_INSIDE_SPHERE" },
};
const Labelmap = ToolEnums.SegmentationRepresentations.Labelmap;
const PINK: Types.Color = [236, 111, 152, 255];
const LIGHT: Types.Color = [232, 236, 241, 255];
const PLANES: Plane[] = ["axial", "sagittal", "coronal"];
const ORIENTATION: Record<Plane, Enums.OrientationAxis> = {
  axial: Enums.OrientationAxis.AXIAL,
  sagittal: Enums.OrientationAxis.SAGITTAL,
  coronal: Enums.OrientationAxis.CORONAL,
};
// the same planes snapped to the study's own grid, so a slice on screen is exactly one layer of voxels
const ALIGNED: Record<Plane, Enums.OrientationAxis> = {
  axial: Enums.OrientationAxis.AXIAL_REFORMAT,
  sagittal: Enums.OrientationAxis.SAGITTAL_REFORMAT,
  coronal: Enums.OrientationAxis.CORONAL_REFORMAT,
};
// the model's proposal is an outline only; filled once corrected
const maskFill = (state: MaskState) => (state === "corrected" ? 0.3 : state === "proposed" ? 0 : 0.15);
const css = ([r, g, b]: Types.Color) => `rgb(${r} ${g} ${b})`;
// a trackpad sends many small wheel events; one slice per this much scrolling
const WHEEL_STEP = 60;
// main view and side column as 1.6 : 1
const DEFAULT_SPLIT = 1.6 / 2.6;
// room between the mask and its frame, never less than a few pixels on screen
const FRAME_MARGIN_MM = 5;
const FRAME_MARGIN_PX = 9;
// the smallest frame on screen, and the share of the view past which it hides
const FRAME_MIN_PX = 24;
const FRAME_HIDE_SHARE = 0.4;
// only a band just outside the frame takes clicks, so the brush keeps the inside
const FRAME_HIT_PX = 10;
// slices before and after a lesion that still show its frame, faded
const FRAME_NEAR_SLICES = 2;
// after zooming to it the mask fills about this share of the view
const MASK_SHARE = 0.4;

interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

// a frame on screen; off when the slice on screen misses its lesion, by `away` slices
interface Frame extends Rect {
  on: boolean;
  away: number;
}

type Problem = DicomWebError["kind"] | "no-study";

interface Props {
  studyUid: string | null;
  // the mask on screen (editable in review) and, optionally, the model's own mask drawn as an outline;
  // null starts from an empty labelmap
  mask: SegRef | null;
  modelMask?: SegRef | null;
  // the series the model read; without them we guess by name
  roles?: { pre: string | null; post1: string | null; post2: string | null } | null;
  series: Series;
  maskState: MaskState;
  showMask: boolean;
  tool?: Tool;
  editable?: boolean;
  modelOutline?: boolean;
  // a frame around every lesion of the mask that zooms to it on click
  maskFrame?: boolean;
  brushShape?: BrushShape;
  // radius in mm, so the brush covers the same tissue at any zoom
  brushRadius?: number;
  onEdit?: () => void;
  onSeriesFound?: (available: Series[]) => void;
  // false when the series on screen has a different grid than the mask
  onGridMatch?: (same: boolean) => void;
  onWindow?: (window: { width: number; center: number }) => void;
  // where the mask is on the main plane and how it differs from the model's, after every change
  onMaskInfo?: (info: MaskInfo) => void;
  // which plane is big and whether the others show; the page keeps it (useViewerLayout)
  layout: Layout;
  onLayout: Dispatch<SetStateAction<Layout>>;
  // the mask in 3D, over the slices
  show3d?: boolean;
}

export interface MaskInfo {
  slices: number;
  gaps: number[];
  edited: number;
  // the slice on screen in the main view differs from the model's mask
  currentEdited: boolean;
  sizeMm: number | null;
}

export interface ViewerHandle {
  undo: () => void;
  restoreModel: () => void;
  resetWindow: () => void;
  // fills the slices between the drawn ones; resolves false when there was nothing to fill
  interpolate: () => Promise<boolean>;
  // the model's mask back on the main view's current slice; false when it already matched
  restoreSlice: () => boolean;
  goToSlice: (index: number) => void;
  // the corrections as a small box to keep as a draft, and back
  getPatch: () => MaskPatch | null;
  // the mask on screen as a DICOM SEG on the pre phase, for approving a correction; throws SegExportError
  exportSeg: () => Blob;
  applyPatch: (patch: MaskPatch) => boolean;
}

async function loadVolume(studyUid: string, seriesUid: string) {
  const volumeId = `cornerstoneStreamingImageVolume:${seriesUid}`;
  if (!cache.getVolume(volumeId)) {
    const imageIds = await seriesImageIds(studyUid, seriesUid);
    if (imageIds.length < 2) throw new DicomWebError("single-image");
    const volume = await volumeLoader.createAndCacheVolume(volumeId, { imageIds });
    (volume as Types.IStreamingImageVolume).load();
  }
  return cache.getVolume(volumeId);
}

// The grid the masks lie on: the images of the pre phase (ADR 0004), only their geometry, no pixels.
async function gridVolume(imageIds: string[]) {
  const volumeId = `cornerstoneStreamingImageVolume:grid:${imageIds[0]}:${imageIds.length}`;
  return cache.getVolume(volumeId) ?? (await volumeLoader.createAndCacheVolume(volumeId, { imageIds }));
}

// an empty labelmap over the volume's grid, with the SEG painted into it when there is one
async function addMask(segmentationId: string, volume: Types.IImageVolume, seg: SegRef | null) {
  const labelmap = volumeLoader.createAndCacheDerivedLabelmapVolume(volume.volumeId, { volumeId: segmentationId });
  segmentation.addSegmentations([{ segmentationId, representation: { type: Labelmap, data: { volumeId: segmentationId } } }]);
  return seg ? (await paintSeg(labelmap, seg)).center : null;
}

// the labelmap read through its own slices, so a brush stroke does not copy the whole volume
function voxelReader(labelmap: Types.IImageVolume): VoxelAt {
  const width = labelmap.dimensions[0];
  const layers = labelmapLayers(labelmap);
  return (i, j, k) => layers[k][j * width + i];
}

function sameGrid(a: Types.IImageVolume, b: Types.IImageVolume) {
  const close = (x: ArrayLike<number>, y: ArrayLike<number>) => Array.from(x).every((v, i) => Math.abs(v - y[i]) < 1e-3);
  return close(a.dimensions, b.dimensions) && close(a.spacing, b.spacing) && close(a.direction, b.direction) && close(a.origin, b.origin);
}

function removeMask(segmentationId: string) {
  if (segmentation.state.getSegmentation(segmentationId)) segmentation.removeSegmentation(segmentationId);
  if (cache.getVolume(segmentationId)) cache.removeVolumeLoadObject(segmentationId);
}

// the eight corners of a lesion's box in world space, at the outer edges of its voxels
function boxCorners(labelmap: Types.IImageVolume, [min, max]: Box) {
  return Array.from({ length: 8 }, (_, n) =>
    csUtils.transformIndexToWorld(labelmap.imageData!, [0, 1, 2].map((a) => ((n >> a) & 1 ? max[a] + 0.5 : min[a] - 0.5)) as Types.Point3),
  );
}

// where the corners land on the canvas, in CSS pixels
function project(viewport: Types.IViewport, corners: Types.Point3[]): Rect {
  const points = corners.map((corner) => viewport.worldToCanvas(corner));
  const xs = points.map((p) => p[0]);
  const ys = points.map((p) => p[1]);
  const x = Math.min(...xs);
  const y = Math.min(...ys);
  return { x, y, w: Math.max(...xs) - x, h: Math.max(...ys) - y };
}

function drawFrame(group: SVGGElement, frame: Frame) {
  group.querySelectorAll("rect").forEach((el) => drawRect(el, frame));
  group.classList.toggle("viewer__frame-group--off", !frame.on);
  group.classList.toggle("viewer__frame-group--far", frame.away > 1);
}

function drawRect(el: SVGRectElement, rect: Rect) {
  // the hit band sits on a box grown by half its width, so it covers only the outside
  const grow = el.classList.contains("viewer__frame-hit") ? FRAME_HIT_PX / 2 : 0;
  const x = rect.x - grow;
  const y = rect.y - grow;
  const w = rect.w + 2 * grow;
  const h = rect.h + 2 * grow;
  el.setAttribute("x", String(x));
  el.setAttribute("y", String(y));
  el.setAttribute("width", String(w));
  el.setAttribute("height", String(h));
}

// slice index of a world point in this viewport, plus the slice spacing
function sliceOf(viewport: Types.IVolumeViewport, world: Types.Point3) {
  const camera = viewport.getCamera();
  const { spacingInNormalDirection } = csUtils.getTargetVolumeAndSpacingInNormalDir(viewport, camera);
  const offset = [0, 1, 2].reduce((sum, a) => sum + (world[a] - camera.focalPoint![a]) * camera.viewPlaneNormal![a], 0);
  const now = csUtils.getImageSliceDataForVolumeViewport(viewport)!;
  const index = Math.max(0, Math.min(now.numberOfSlices - 1, now.imageIndex + Math.round(offset / spacingInNormalDirection)));
  return { index, spacing: spacingInNormalDirection };
}

const Viewer = forwardRef<ViewerHandle, Props>(function Viewer(
  {
    studyUid,
    mask,
    modelMask = null,
    roles = null,
    series,
    maskState,
    showMask,
    tool = "window",
    editable = false,
    modelOutline = false,
    maskFrame = false,
    brushShape = "circle",
    brushRadius = 5,
    onEdit,
    onSeriesFound,
    onGridMatch,
    onWindow,
    onMaskInfo,
    layout,
    onLayout: setLayout,
    show3d = false,
  },
  ref,
) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, "");
  const ids = useMemo(
    () => ({
      axial: `axial-${uid}`,
      sagittal: `sagittal-${uid}`,
      coronal: `coronal-${uid}`,
      tools: `tools-${uid}`,
      mask: `mask-${uid}`,
      model: `model-${uid}`,
    }),
    [uid],
  );
  const rootEl = useRef<HTMLDivElement>(null);
  const els = useRef<Record<Plane, HTMLDivElement | null>>({ axial: null, sagittal: null, coronal: null });
  const engine = useRef<ReturnType<typeof getEngine> | null>(null);
  const seriesUids = useRef<Partial<Record<Series, string>>>({});
  // the pre images the masks lie on; null when they could not be found and the masks lie on post
  const gridImageIds = useRef<string[] | null>(null);
  const editing = useRef<{ changed: boolean } | null>(null);
  const hovered = useRef<Plane | null>(null);
  // a plane's camera scale from before the user zoomed or panned it; none means it still fits the view
  const fitScale = useRef<Partial<Record<Plane, number>>>({});
  const panning = useRef(false);
  const callbacks = useRef({ onEdit, onSeriesFound, onGridMatch, onWindow, onMaskInfo });
  callbacks.current = { onEdit, onSeriesFound, onGridMatch, onWindow, onMaskInfo };
  // the mask as the model drew it, to tell which slices the radiologist changed
  const original = useRef<Uint8Array | null>(null);
  // the model's mask for the 3D view of the corrections: its own SEG when the case brings one (a
  // corrected mask opened again), else the mask as it was loaded, before this session's edits
  const modelVoxels = useCallback(
    () => (modelMask ? ((cache.getVolume(ids.model)?.voxelManager?.getCompleteScalarDataArray?.() as ArrayLike<number> | undefined) ?? null) : original.current),
    [modelMask, ids],
  );
  // where the planes open: the middle of the mask, once it is known
  const maskCenter = useRef<Types.Point3 | null>(null);
  // the mask split into lesions at its last recount, and the corners of every lesion's box for its frame
  const lesions = useRef<Lesion[]>([]);
  const frameCorners = useRef<Types.Point3[][]>([]);
  // the frames move straight in the DOM after every render of the image, so they never trail behind it
  const frameEls = useRef<Record<string, SVGGElement | null>>({});
  const frameRects = useRef<Partial<Record<Plane, (Frame | null)[]>>>({});
  const frameAnimation = useRef(0);
  // Z goes from one lesion to the next
  const nextLesion = useRef(0);
  // a click on a frame in a side view makes it the main one first, then zooms once it has grown
  const zoomAfterLayout = useRef<number | null>(null);
  // the double click that follows a click on a frame must not switch the layout too
  const frameClickedAt = useRef(0);

  const [problem, setProblem] = useState<Problem | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [loaded, setLoaded] = useState(false);
  const [shown, setShown] = useState<Series | null>(null);
  // the volume of the series on screen, for the body outline in 3D
  const [shownVolume, setShownVolume] = useState<string | null>(null);
  const [slices, setSlices] = useState<Record<Plane, { index: number; count: number }>>({
    axial: { index: 0, count: 0 },
    sagittal: { index: 0, count: 0 },
    coronal: { index: 0, count: 0 },
  });
  // the window was dragged away from the study's own; offers a way back in the header
  const [windowChanged, setWindowChanged] = useState(false);
  const [zoom, setZoom] = useState<number | null>(null);
  const [extents, setExtents] = useState<Partial<Record<Plane, Extent>>>({});
  const [frames, setFrames] = useState<Partial<Record<Plane, boolean[]>>>({});
  const [grab, setGrab] = useState(false);
  // the outline of the mask (outline.ts): smooth off the brush, voxel edges while painting; the lines of the
  // slice on screen kept per plane and drawn straight into the SVG after every render, like the frames
  const outline = useRef<{
    on: boolean;
    voxels: boolean;
    at: VoxelAt | null;
    lines: Partial<Record<Plane, { key: string; lines: Types.Point3[][] }>>;
  }>({ on: false, voxels: false, at: null, lines: {} });
  const outlineEls = useRef<Partial<Record<Plane, SVGGElement | null>>>({});

  const show3dRef = useRef(show3d);
  show3dRef.current = show3d;
  const { main, single, split } = layout;
  // the zoom slider runs on log2, so 1×, 2×, 4× and 8× are evenly spaced
  const zoomLevel = Math.min(3, Math.max(0, Math.log2(zoom ?? 1)));
  const mainRef = useRef(main);
  mainRef.current = main;
  const viewports = useMemo(() => PLANES.map((plane) => ids[plane]), [ids]);
  const shownRef = useRef(shown);
  shownRef.current = shown;
  const painting = editable && (tool === "brush" || tool === "threshold" || tool === "eraser") && !grab;
  const paintingRef = useRef(painting);
  paintingRef.current = painting;
  panning.current = tool === "pan" || grab;
  const windowing = useRef(false);
  windowing.current = !grab && (tool === "window" || (!editable && tool !== "pan"));

  useEffect(() => {
    const rendering = getEngine();
    const elements = { ...els.current } as Record<Plane, HTMLDivElement>;
    for (const plane of PLANES) {
      rendering.enableElement({
        viewportId: ids[plane],
        element: elements[plane],
        type: Enums.ViewportType.ORTHOGRAPHIC,
        defaultOptions: { orientation: ORIENTATION[plane], background: [0, 0, 0] as Types.Point3 },
      });
    }
    engine.current = rendering;

    const group = ToolGroupManager.createToolGroup(ids.tools)!;
    [PanTool, WindowLevelTool, ZoomTool, BrushTool].forEach((tool) => group.addTool(tool.toolName));
    group.addToolInstance(ERASER, BrushTool.toolName, { activeStrategy: "ERASE_INSIDE_CIRCLE" });
    // the threshold range is taken around the clicked point, so there is no range to set by hand
    group.addToolInstance(THRESHOLD, BrushTool.toolName, {
      activeStrategy: "THRESHOLD_INSIDE_CIRCLE",
      threshold: { isDynamic: true, dynamicRadius: 3 },
    });
    // the brush has its own keys (I, E, Enter, Esc) that clash with the app's shortcuts
    for (const name of [BrushTool.toolName, ERASER, THRESHOLD]) group.getToolInstance(name).configuration.actions = {};
    group.addTool(ReferenceLinesTool.toolName, { sourceViewportId: ids[mainRef.current] });
    for (const id of viewports) group.addViewport(id, ENGINE_ID);
    // pan and zoom work with any tool: middle button pans, right button zooms (Ctrl + wheel is handled below)
    group.setToolActive(PanTool.toolName, { bindings: [{ mouseButton: ToolEnums.MouseBindings.Auxiliary }] });
    group.setToolActive(ZoomTool.toolName, { bindings: [{ mouseButton: ToolEnums.MouseBindings.Secondary }] });
    group.setToolEnabled(ReferenceLinesTool.toolName);

    const resize = new ResizeObserver(() => rendering.resize(true, true));
    for (const plane of PLANES) resize.observe(elements[plane]);

    const onCamera = (event: Event) => {
      const { viewportId } = (event as CustomEvent<{ viewportId: string }>).detail;
      const plane = PLANES.find((p) => ids[p] === viewportId);
      if (!plane) return;
      const data = csUtils.getImageSliceDataForVolumeViewport(rendering.getViewport(viewportId) as Types.IVolumeViewport);
      if (data) setSlices((s) => ({ ...s, [plane]: { index: data.imageIndex, count: data.numberOfSlices } }));
      if (plane === mainRef.current) setZoom(zoomOf(plane));
    };
    for (const plane of PLANES) elements[plane].addEventListener(Enums.Events.CAMERA_MODIFIED, onCamera);

    const onRendered = (event: Event) => {
      const { viewportId } = (event as CustomEvent<{ viewportId: string }>).detail;
      const plane = PLANES.find((p) => ids[p] === viewportId);
      if (!plane) return;
      placeFrames([plane]);
      drawOutline([plane]);
    };
    for (const plane of PLANES) elements[plane].addEventListener(Enums.Events.IMAGE_RENDERED, onRendered);

    const onVoi = (event: Event) => {
      const { viewportId, range } = (event as CustomEvent<{ viewportId: string; range: Types.VOIRange }>).detail;
      if (viewportId !== ids[mainRef.current] || !range) return;
      callbacks.current.onWindow?.({ width: range.upper - range.lower, center: (range.upper + range.lower) / 2 });
    };
    for (const plane of PLANES) elements[plane].addEventListener(Enums.Events.VOI_MODIFIED, onVoi);

    // a stroke counts as an edit only if it actually changed the labelmap
    const onModified = (event: Event) => {
      const { segmentationId } = (event as CustomEvent<{ segmentationId: string }>).detail;
      if (editing.current && segmentationId === ids.mask) editing.current.changed = true;
    };
    const onUp = () => {
      if (editing.current?.changed) callbacks.current.onEdit?.();
      editing.current = null;
    };
    eventTarget.addEventListener(ToolEnums.Events.SEGMENTATION_DATA_MODIFIED, onModified);
    window.addEventListener("pointerup", onUp);

    const planeOf = (target: EventTarget | null) => PLANES.find((plane) => elements[plane].contains(target as Node));

    // a click without a drag inside a frame zooms to its lesion, unless the tool paints
    let pressed: { plane: Plane; x: number; y: number } | null = null;
    const onMouseUp = (event: MouseEvent) => {
      const start = pressed;
      pressed = null;
      if (!start || paintingRef.current || Math.hypot(event.clientX - start.x, event.clientY - start.y) > 4) return;
      const lesion = frameAt(start.plane, event.clientX, event.clientY);
      if (lesion === null) return;
      frameClickedAt.current = performance.now();
      openFrame(start.plane, lesion);
    };
    window.addEventListener("mouseup", onMouseUp, true);

    // Shift + click points all planes at the same spot; it must not reach the brush
    const onMouseDown = (event: MouseEvent) => {
      const plane = planeOf(event.target);
      if (!plane) return;
      pressed = event.button === 0 && !event.shiftKey ? { plane, x: event.clientX, y: event.clientY } : null;
      if (event.button === 1 || event.button === 2 || (event.button === 0 && panning.current && !event.shiftKey)) startZoom(plane);
      if (event.button === 0 && windowing.current && !event.shiftKey) setWindowChanged(true);
      if (!event.shiftKey || event.button !== 0) return;
      event.stopPropagation();
      event.preventDefault();
      const source = rendering.getViewport(ids[plane]) as Types.IVolumeViewport;
      const box = source.element.getBoundingClientRect();
      const world = source.canvasToWorld([event.clientX - box.left, event.clientY - box.top]);
      for (const other of PLANES) {
        if (other === plane) continue;
        const viewport = rendering.getViewport(ids[other]) as Types.IVolumeViewport;
        csUtils.jumpToSlice(viewport.element, { imageIndex: sliceOf(viewport, world).index });
      }
    };

    // the wheel scrolls slices one at a time; Ctrl + wheel (a trackpad pinch too) zooms towards the pointer
    let wheelTotal = 0;
    const onWheel = (event: WheelEvent) => {
      const plane = planeOf(event.target);
      if (!plane) return;
      event.stopPropagation();
      event.preventDefault();
      if (event.ctrlKey) {
        const viewport = rendering.getViewport(ids[plane]) as Types.IVolumeViewport;
        const box = viewport.element.getBoundingClientRect();
        const point: Types.Point2 = [event.clientX - box.left, event.clientY - box.top];
        const before = viewport.canvasToWorld(point);
        startZoom(plane);
        const lines = event.deltaMode === WheelEvent.DOM_DELTA_PIXEL ? event.deltaY : event.deltaY * 30;
        viewport.setZoom(viewport.getZoom() * Math.min(1.5, Math.max(0.67, Math.exp(-lines * 0.002))));
        const after = viewport.canvasToWorld(point);
        const { focalPoint, position } = viewport.getCamera();
        const shift = [0, 1, 2].map((a) => before[a] - after[a]);
        viewport.setCamera({
          focalPoint: focalPoint!.map((v, a) => v + shift[a]) as Types.Point3,
          position: position!.map((v, a) => v + shift[a]) as Types.Point3,
        });
        viewport.render();
        return;
      }
      wheelTotal += event.deltaMode === WheelEvent.DOM_DELTA_PIXEL ? event.deltaY : Math.sign(event.deltaY) * WHEEL_STEP;
      if (Math.abs(wheelTotal) < WHEEL_STEP) return;
      csUtils.scroll(rendering.getViewport(ids[plane]), { delta: Math.sign(wheelTotal) });
      wheelTotal = 0;
    };
    const root = rootEl.current!;
    root.addEventListener("mousedown", onMouseDown, true);
    root.addEventListener("wheel", onWheel, { capture: true, passive: false });

    return () => {
      for (const plane of PLANES) elements[plane].removeEventListener(Enums.Events.CAMERA_MODIFIED, onCamera);
      for (const plane of PLANES) elements[plane].removeEventListener(Enums.Events.IMAGE_RENDERED, onRendered);
      for (const plane of PLANES) elements[plane].removeEventListener(Enums.Events.VOI_MODIFIED, onVoi);
      eventTarget.removeEventListener(ToolEnums.Events.SEGMENTATION_DATA_MODIFIED, onModified);
      window.removeEventListener("pointerup", onUp);
      window.removeEventListener("mouseup", onMouseUp, true);
      root.removeEventListener("mousedown", onMouseDown, true);
      root.removeEventListener("wheel", onWheel, true);
      resize.disconnect();
      ToolGroupManager.destroyToolGroup(ids.tools);
      for (const id of viewports) rendering.disableElement(id);
      engine.current = null;
    };
    // startZoom, zoomOf, placeFrames, drawOutline, frameAt and openFrame only read refs
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids, viewports]);

  // study + masks
  useEffect(() => {
    let cancelled = false;
    setProblem(null);
    setLoaded(false);
    setShown(null);
    setShownVolume(null);
    setExtents({});
    if (!studyUid) {
      setProblem("no-study");
      return;
    }
    (async () => {
      const found = roles?.post1
        ? { post: roles.post1, ...(roles.post2 ? { post2: roles.post2 } : {}), ...(roles.pre ? { pre: roles.pre } : {}) }
        : await findSeries(studyUid);
      if (cancelled) return;
      seriesUids.current = found;
      callbacks.current.onSeriesFound?.(Object.keys(found) as Series[]);
      const main = await loadVolume(studyUid, found.post!);
      if (cancelled || !main) return;
      // The masks lie on the pre phase, so a correction is saved on the images the model read (ADR 0004):
      // the ones its SEG names, else the series taken for pre. On screen any phase shows them in place.
      const reference = await (mask ? segSourceImageIds(studyUid, mask) : found.pre ? seriesImageIds(studyUid, found.pre) : Promise.resolve(null)).catch(() => null);
      if (cancelled) return;
      const grid = reference && reference.length > 1 ? await gridVolume(reference) : null;
      if (cancelled) return;
      gridImageIds.current = grid ? reference : null;
      maskCenter.current = await addMask(ids.mask, grid ?? main, mask);
      if (cancelled) return;
      original.current = (cache.getVolume(ids.mask)!.voxelManager!.getCompleteScalarDataArray!() as Uint8Array).slice();
      if (modelMask) await addMask(ids.model, grid ?? main, modelMask);
      if (cancelled) return;
      setLoaded(true);
    })().catch((error) => !cancelled && setProblem(error instanceof DicomWebError ? error.kind : "unavailable"));

    return () => {
      cancelled = true;
      removeMask(ids.mask);
      removeMask(ids.model);
    };
  }, [ids, studyUid, mask, modelMask, roles, attempt]);

  // series on screen; keeps the slice and zoom when switching
  useEffect(() => {
    const rendering = engine.current;
    if (!loaded || !studyUid || !rendering) return;
    let cancelled = false;
    const seriesUid = seriesUids.current[series] ?? seriesUids.current.post!;
    const cameras = shownRef.current ? viewports.map((id) => rendering.getViewport(id).getCamera()) : null;

    (async () => {
      const volume = await loadVolume(studyUid, seriesUid);
      if (cancelled || !volume) return;
      await setVolumesForViewports(rendering, [{ volumeId: volume.volumeId }], viewports);
      if (cancelled) return;
      for (const id of viewports) {
        const masks = modelMask ? [ids.mask, ids.model] : [ids.mask];
        for (const segmentationId of masks) {
          if (!segmentation.state.getSegmentationRepresentations(id, { segmentationId }).length) {
            segmentation.addLabelmapRepresentationToViewport(id, [{ segmentationId }]);
          }
        }
        segmentation.activeSegmentation.setActiveSegmentation(id, ids.mask);
      }
      callbacks.current.onGridMatch?.(sameGrid(volume, cache.getVolume(ids.mask)!));
      // the masks were painted before they had an actor, so push them to the GPU now
      segmentation.triggerSegmentationEvents.triggerSegmentationDataModified(ids.mask);
      if (modelMask) segmentation.triggerSegmentationEvents.triggerSegmentationDataModified(ids.model);

      if (cameras) {
        viewports.forEach((id, i) => rendering.getViewport(id).setCamera(cameras[i]));
      } else {
        for (const plane of PLANES) (rendering.getViewport(ids[plane]) as Types.IVolumeViewport).setOrientation(ALIGNED[plane], false, true);
      }
      const center = maskCenter.current;
      if (!cameras && center) {
        // open every plane on the lesion
        for (const plane of PLANES) {
          const viewport = rendering.getViewport(ids[plane]) as Types.IVolumeViewport;
          await csUtils.jumpToSlice(viewport.element, { imageIndex: sliceOf(viewport, center).index });
        }
      }
      rendering.render();
      setWindowChanged(false);
      setShown(series);
      setShownVolume(volume.volumeId);
    })().catch((error) => !cancelled && setProblem(error instanceof DicomWebError ? error.kind : "unavailable"));

    return () => {
      cancelled = true;
    };
  }, [ids, viewports, loaded, series, studyUid, mask, modelMask]);

  // Off a brush, the mask is drawn as a smooth outline; while drawing, as its voxel edges over the labelmap's
  // own fill, so the doctor sees exactly what the brush changes
  const drawing = editable && (tool === "brush" || tool === "threshold" || tool === "eraser");

  // proposal and corrections in pink, a confirmed model mask in light grey
  useEffect(() => {
    if (!shown || !segmentation.state.getSegmentation(ids.mask)) return;
    for (const id of viewports) {
      segmentation.config.visibility.setSegmentationRepresentationVisibility(id, { segmentationId: ids.mask, type: Labelmap }, showMask && drawing);
      segmentation.config.color.setSegmentIndexColor(id, ids.mask, 1, maskState === "confirmed" ? LIGHT : PINK);
      segmentation.config.style.setRenderInactiveSegmentations(id, true);
      if (modelMask) {
        segmentation.config.visibility.setSegmentationRepresentationVisibility(id, { segmentationId: ids.model, type: Labelmap }, showMask && modelOutline);
        segmentation.config.color.setSegmentIndexColor(id, ids.model, 1, PINK);
      }
    }
    const fill = maskFill(maskState);
    segmentation.config.style.setStyle(
      { type: Labelmap, segmentationId: ids.mask },
      { renderOutline: false, renderOutlineInactive: false, fillAlpha: fill, fillAlphaInactive: fill },
    );
    if (modelMask) {
      segmentation.config.style.setStyle(
        { type: Labelmap, segmentationId: ids.model },
        { renderFill: false, renderFillInactive: false, outlineWidth: 2, outlineWidthInactive: 2 },
      );
    }
    outline.current.on = showMask;
    outline.current.voxels = drawing;
    drawOutline();
    engine.current?.render();
    // drawOutline only reads refs
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids, viewports, modelMask, shown, maskState, showMask, modelOutline, drawing]);

  // the outline follows every change to the mask
  useEffect(() => {
    const onModified = (event: Event) => {
      if ((event as CustomEvent<{ segmentationId: string }>).detail.segmentationId !== ids.mask) return;
      outline.current.at = null;
      outline.current.lines = {};
      drawOutline();
    };
    eventTarget.addEventListener(ToolEnums.Events.SEGMENTATION_DATA_MODIFIED, onModified);
    return () => eventTarget.removeEventListener(ToolEnums.Events.SEGMENTATION_DATA_MODIFIED, onModified);
    // drawOutline only reads refs
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids]);

  // Space held down turns any tool into the hand for a moment
  useEffect(() => {
    const group = ToolGroupManager.getToolGroup(ids.tools);
    if (!group) return;
    const names: Record<Tool, string> = {
      brush: BrushTool.toolName,
      threshold: THRESHOLD,
      eraser: ERASER,
      pan: PanTool.toolName,
      window: WindowLevelTool.toolName,
    };
    const primary = grab ? PanTool.toolName : names[editable || tool === "pan" ? tool : "window"];
    for (const name of Object.values(names)) if (name !== primary) group.setToolPassive(name);
    group.setToolActive(primary, { bindings: [{ mouseButton: ToolEnums.MouseBindings.Primary }] });
  }, [ids, tool, editable, grab]);

  useEffect(() => {
    const group = ToolGroupManager.getToolGroup(ids.tools);
    if (!group) return;
    group.setToolConfiguration(BrushTool.toolName, { activeStrategy: STRATEGY[brushShape].brush });
    group.setToolConfiguration(THRESHOLD, { activeStrategy: STRATEGY[brushShape].threshold });
    group.setToolConfiguration(ERASER, { activeStrategy: STRATEGY[brushShape].eraser });
    toolUtils.segmentation.setBrushSizeForToolGroup(ids.tools, brushRadius);
  }, [ids, brushShape, brushRadius]);

  // where the mask is in every plane and which slices were changed, recounted in a quiet moment after every change
  useEffect(() => {
    if (!shown) return;
    let cancel = () => {};
    const update = () => {
      const labelmap = cache.getVolume(ids.mask);
      if (!labelmap) return;
      const next: Partial<Record<Plane, Extent>> = {};
      lesions.current = maskLesions(labelmap);
      for (const plane of PLANES) {
        const viewport = engine.current?.getViewport(ids[plane]) as Types.IVolumeViewport | undefined;
        if (!viewport) continue;
        // only the main plane shows edits, the others need no comparison
        const compare = plane === main ? original.current : null;
        next[plane] = maskExtent(labelmap, viewport.getCamera().viewPlaneNormal!, (world) => sliceOf(viewport, world).index, compare, lesions.current);
      }
      setExtents(next);
    };
    const onModified = (event: Event) => {
      if ((event as CustomEvent<{ segmentationId: string }>).detail.segmentationId !== ids.mask) return;
      cancel();
      cancel = afterQuiet(update, 200);
    };
    update();
    eventTarget.addEventListener(ToolEnums.Events.SEGMENTATION_DATA_MODIFIED, onModified);
    return () => {
      cancel();
      eventTarget.removeEventListener(ToolEnums.Events.SEGMENTATION_DATA_MODIFIED, onModified);
    };
  }, [ids, main, shown]);

  // the frames follow the mask after every change to it
  useEffect(() => {
    const labelmap = cache.getVolume(ids.mask);
    frameCorners.current = maskFrame && labelmap ? lesions.current.map(({ box }) => boxCorners(labelmap, box)) : [];
    nextLesion.current = 0;
    placeFrames();
    // placeFrames only reads refs
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids, extents, main, maskFrame]);

  // reference lines show where the main plane cuts the others
  useEffect(() => {
    const group = ToolGroupManager.getToolGroup(ids.tools);
    if (!group) return;
    group.setToolConfiguration(ReferenceLinesTool.toolName, { sourceViewportId: ids[main] });
    if (single) group.setToolDisabled(ReferenceLinesTool.toolName);
    else group.setToolEnabled(ReferenceLinesTool.toolName);
    setZoom(zoomOf(main));
    engine.current?.render();
    // zoomOf only reads refs
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids, main, single, shown]);

  // the grid changes size when the layout does, so the canvases follow on the next frame
  useEffect(() => {
    const frame = requestAnimationFrame(() => {
      engine.current?.resize(true, true);
      placeFrames();
      if (zoomAfterLayout.current !== null) zoomToMask(main, zoomAfterLayout.current);
      zoomAfterLayout.current = null;
    });
    return () => cancelAnimationFrame(frame);
    // placeFrames and zoomToMask only read refs
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [main, single, split]);

  useEffect(() => {
    const viewportOf = (plane: Plane) => engine.current?.getViewport(ids[plane]);
    const onKey = (event: KeyboardEvent) => {
      if (show3dRef.current || (event.target as HTMLElement).matches("input, select, textarea")) return;
      // only over the images, so Space still presses a focused button elsewhere
      if (event.key === " " && hovered.current) {
        event.preventDefault();
        if (!event.repeat) setGrab(true);
        return;
      }
      if (event.metaKey || event.ctrlKey || event.altKey) return;
      const plane = hovered.current ?? mainRef.current;
      if (event.key === "ArrowUp" || event.key === "ArrowDown") {
        const viewport = viewportOf(plane);
        if (!viewport) return;
        event.preventDefault();
        csUtils.scroll(viewport, { delta: event.key === "ArrowDown" ? 1 : -1 });
      } else if (event.key === "1" || event.key === "2" || event.key === "3") {
        setLayout((l) => ({ ...l, main: PLANES[Number(event.key) - 1] }));
      } else if (event.key === "v") {
        setLayout((l) => ({ ...l, single: !l.single }));
      } else if (event.key === "+" || event.key === "=" || event.key === "-") {
        zoomBy(event.key === "-" ? 0.8 : 1.25);
      } else if (event.key === "0") {
        fit();
      } else if (event.key === "z" && frameCorners.current.length) {
        zoomToMask(mainRef.current, nextLesion.current++ % frameCorners.current.length);
      }
    };
    const onKeyUp = (event: KeyboardEvent) => {
      if (event.key === " ") setGrab(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("keyup", onKeyUp);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("keyup", onKeyUp);
    };
    // fit and zoomToMask only read refs
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ids]);

  useImperativeHandle(
    ref,
    () => ({
      undo: () => historyMemo.undo(),
      restoreModel: () => {
        const labelmap = cache.getVolume(ids.mask);
        if (!labelmap || !original.current) return;
        // the copy taken when the SEG was loaded, so no second download
        labelmap.voxelManager!.setCompleteScalarDataArray!(original.current.slice());
        segmentation.triggerSegmentationEvents.triggerSegmentationDataModified(ids.mask);
      },
      resetWindow,
      interpolate: async () => {
        const labelmap = cache.getVolume(ids.mask);
        if (!labelmap) return false;
        const voxels = labelmap.voxelManager!;
        const before = (voxels.getCompleteScalarDataArray!() as Uint8Array).slice();
        const viewport = engine.current?.getViewport(ids[mainRef.current]) as Types.IVolumeViewport | undefined;
        if (!viewport) return false;
        // let the button show that it is working before the main thread gets busy
        await new Promise(requestAnimationFrame);
        const after = interpolateMask(labelmap, viewport.getCamera().viewPlaneNormal!);
        if (!after) return false;
        const show = (data: ArrayLike<number>) => {
          voxels.setCompleteScalarDataArray!(data);
          segmentation.triggerSegmentationEvents.triggerSegmentationDataModified(ids.mask);
        };
        show(after);
        // one undo takes the whole fill back
        historyMemo.push({ restoreMemo: (undo) => show(undo ? before : after) });
        callbacks.current.onEdit?.();
        return true;
      },
      restoreSlice: () => {
        const labelmap = cache.getVolume(ids.mask);
        const viewport = engine.current?.getViewport(ids[mainRef.current]) as Types.IVolumeViewport | undefined;
        if (!labelmap || !viewport || !original.current) return false;
        const current = csUtils.getImageSliceDataForVolumeViewport(viewport)!.imageIndex;
        const redo = restoreSlice(labelmap, original.current, viewport.getCamera().viewPlaneNormal!, (world) => sliceOf(viewport, world).index, current);
        if (!redo) return false;
        segmentation.triggerSegmentationEvents.triggerSegmentationDataModified(ids.mask);
        historyMemo.push({
          restoreMemo: (undo) => {
            redo(!!undo);
            segmentation.triggerSegmentationEvents.triggerSegmentationDataModified(ids.mask);
          },
        });
        callbacks.current.onEdit?.();
        return true;
      },
      goToSlice: (index) => jump(index),
      getPatch: () => {
        const labelmap = cache.getVolume(ids.mask);
        return labelmap && original.current ? maskPatch(labelmap, original.current) : null;
      },
      exportSeg: () => {
        const labelmap = cache.getVolume(ids.mask);
        const imageIds = gridImageIds.current;
        if (!labelmap || !imageIds) throw new SegExportError("no-reference");
        const bytes = exportSeg(labelmap, imageIds, (imageId) => naturalizedHeader(wadors.metaDataManager.get(imageId) as never), {
          softwareVersion: __APP_VERSION__,
        });
        return new Blob([bytes], { type: "application/dicom" });
      },
      applyPatch: (patch) => {
        const labelmap = cache.getVolume(ids.mask);
        if (!labelmap || !applyPatch(labelmap, patch)) return false;
        segmentation.triggerSegmentationEvents.triggerSegmentationDataModified(ids.mask);
        return true;
      },
    }),
    // resetWindow only reads refs and stable ids
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [ids, viewports],
  );

  function resetWindow() {
    for (const id of viewports) (engine.current?.getViewport(id) as Types.IVolumeViewport | undefined)?.resetProperties();
    engine.current?.render();
    setWindowChanged(false);
  }

  function startZoom(plane: Plane) {
    const viewport = engine.current?.getViewport(ids[plane]);
    if (viewport && fitScale.current[plane] === undefined) fitScale.current[plane] = viewport.getCamera().parallelScale;
  }

  function zoomOf(plane: Plane) {
    const base = fitScale.current[plane];
    const scale = engine.current?.getViewport(ids[plane]).getCamera().parallelScale;
    return base && scale ? base / scale : null;
  }

  function zoomBy(factor: number) {
    const viewport = engine.current?.getViewport(ids[mainRef.current]);
    if (!viewport) return;
    startZoom(mainRef.current);
    viewport.setZoom(viewport.getZoom() * factor);
    viewport.render();
  }

  function zoomTo(target: number) {
    zoomBy(target / (zoomOf(mainRef.current) ?? 1));
  }

  function fit() {
    const plane = mainRef.current;
    const viewport = engine.current?.getViewport(ids[plane]);
    if (!viewport) return;
    delete fitScale.current[plane];
    // back to the whole image, on the same slice
    viewport.resetCamera({ resetPan: true, resetZoom: true, resetToCenter: false });
    viewport.render();
    setZoom(null);
  }

  function frameOn(viewport: Types.IViewport, corners: Types.Point3[]): Frame | null {
    const { clientWidth: width, clientHeight: height } = viewport.element;
    if (!width) return null;
    const camera = viewport.getCamera();
    const box = project(viewport, corners);
    const pxPerMm = height / (2 * camera.parallelScale!);
    const margin = Math.max(FRAME_MARGIN_MM * pxPerMm, FRAME_MARGIN_PX);
    const w = Math.max(box.w + 2 * margin, FRAME_MIN_PX);
    const h = Math.max(box.h + 2 * margin, FRAME_MIN_PX);
    if (Math.max(w / width, h / height) > FRAME_HIDE_SHARE) return null;
    // the slice on screen cuts the lesion's box, or lies a few slices off it
    const depths = corners.map((corner) => [0, 1, 2].reduce((sum, a) => sum + (corner[a] - camera.focalPoint![a]) * camera.viewPlaneNormal![a], 0));
    const on = Math.min(...depths) <= 0 && Math.max(...depths) >= 0;
    let away = 0;
    if (!on) {
      const labelmap = cache.getVolume(ids.mask);
      const spacing = labelmap ? csUtils.getSpacingInNormalDirection(labelmap, camera.viewPlaneNormal!) : 0;
      // the box ends half a slice past the lesion's last slice
      away = Math.round(Math.min(...depths.map(Math.abs)) / spacing + 0.5);
      if (!spacing || away > FRAME_NEAR_SLICES) return null;
    }
    return { x: box.x - (w - box.w) / 2, y: box.y - (h - box.h) / 2, w, h, on, away };
  }

  function drawOutline(planes = PLANES) {
    const state = outline.current;
    const labelmap = cache.getVolume(ids.mask);
    for (const plane of planes) {
      const el = outlineEls.current[plane];
      if (!el) continue;
      const viewport = engine.current?.getViewport(ids[plane]) as Types.IVolumeViewport | undefined;
      let d = "";
      if (state.on && labelmap?.imageData && viewport) {
        const camera = viewport.getCamera();
        const axis = axisAlong(labelmap, camera.viewPlaneNormal!);
        const layer = Math.round(csUtils.transformWorldToIndex(labelmap.imageData, camera.focalPoint!)[axis]);
        const key = `${state.voxels ? "edges" : "loops"}:${axis}:${layer}`;
        let traced = state.lines[plane];
        if (traced?.key !== key) {
          state.at ??= voxelReader(labelmap);
          const inside = layer >= 0 && layer < labelmap.dimensions[axis];
          const trace = state.voxels ? layerEdges : layerLoops;
          traced = { key, lines: inside ? trace(state.at, labelmap.dimensions, axis, layer) : [] };
          state.lines[plane] = traced;
        }
        // loops close, voxel edges are open runs
        const close = state.voxels ? "" : "Z";
        d = traced.lines
          .map(
            (line) =>
              line
                .map((ijk, n) => {
                  const [x, y] = viewport.worldToCanvas(csUtils.transformIndexToWorld(labelmap.imageData!, ijk));
                  return `${n ? "L" : "M"}${x.toFixed(1)} ${y.toFixed(1)}`;
                })
                .join("") + close,
          )
          .join("");
      }
      for (const path of el.children) path.setAttribute("d", d);
    }
  }

  function placeFrames(planes = PLANES) {
    let changed = false;
    for (const plane of planes) {
      const viewport = engine.current?.getViewport(ids[plane]);
      const next = viewport ? frameCorners.current.map((corners) => frameOn(viewport, corners)) : [];
      const before = frameRects.current[plane] ?? [];
      if (next.length !== before.length || next.some((frame, n) => !frame !== !before[n])) changed = true;
      frameRects.current[plane] = next;
      next.forEach((frame, n) => {
        const group = frameEls.current[`${plane}:${n}`];
        if (frame && group) drawFrame(group, frame);
      });
    }
    if (changed) setFrames(Object.fromEntries(PLANES.map((plane) => [plane, (frameRects.current[plane] ?? []).map(Boolean)])));
  }

  // centred on the lesion without leaving the slice on screen
  function zoomToMask(plane: Plane, lesion: number) {
    const viewport = engine.current?.getViewport(ids[plane]);
    const corners = frameCorners.current[lesion];
    if (!viewport || !corners) return;
    startZoom(plane);
    const camera = viewport.getCamera();
    const focal = camera.focalPoint!;
    const normal = camera.viewPlaneNormal!;
    const offset = [0, 1, 2].map((a) => corners.reduce((sum, corner) => sum + corner[a], 0) / corners.length - focal[a]);
    const along = offset.reduce((sum, v, a) => sum + v * normal[a], 0);
    const shift = offset.map((v, a) => v - along * normal[a]);
    const box = project(viewport, corners);
    const { clientWidth: width, clientHeight: height } = viewport.element;
    const base = fitScale.current[plane]!;
    const from = { focal, position: camera.position!, scale: camera.parallelScale! };
    const scale = Math.min(base, Math.max(base / 8, (from.scale * Math.max(box.w / width, box.h / height)) / MASK_SHARE));
    const still = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
    const start = performance.now();
    cancelAnimationFrame(frameAnimation.current);
    const step = (now: number) => {
      const p = still ? 1 : Math.min(1, (now - start) / 250);
      const eased = 1 - (1 - p) ** 3;
      const moved = (point: Types.Point3) => point.map((v, a) => v + shift[a] * eased) as Types.Point3;
      viewport.setCamera({ focalPoint: moved(from.focal), position: moved(from.position), parallelScale: from.scale + (scale - from.scale) * eased });
      viewport.render();
      if (p < 1) frameAnimation.current = requestAnimationFrame(step);
    };
    frameAnimation.current = requestAnimationFrame(step);
  }

  const mainExtent = extents[main];
  const currentEdited = !!mainExtent?.edited.includes(slices[main].index);
  useEffect(() => {
    if (!mainExtent) return;
    callbacks.current.onMaskInfo?.({
      slices: mainExtent.slices.length,
      gaps: mainExtent.gaps,
      edited: mainExtent.edited.length,
      currentEdited,
      sizeMm: mainExtent.sizeMm,
    });
  }, [mainExtent, currentEdited]);

  const jumpIn = (plane: Plane, imageIndex: number) => {
    const element = els.current[plane];
    if (element) csUtils.jumpToSlice(element, { imageIndex });
  };
  const jump = (imageIndex: number) => jumpIn(main, imageIndex);
  const makeMain = (plane: Plane) => setLayout((l) => ({ ...l, main: plane }));
  const openFrame = (plane: Plane, lesion: number) => {
    if (plane === mainRef.current) return zoomToMask(plane, lesion);
    zoomAfterLayout.current = lesion;
    makeMain(plane);
  };
  // the smallest frame under the pointer, as the lesion's number
  const frameAt = (plane: Plane, clientX: number, clientY: number) => {
    const box = els.current[plane]?.getBoundingClientRect();
    if (!box) return null;
    const [x, y] = [clientX - box.left, clientY - box.top];
    let found: number | null = null;
    (frameRects.current[plane] ?? []).forEach((frame, n) => {
      if (!frame || x < frame.x || y < frame.y || x > frame.x + frame.w || y > frame.y + frame.h) return;
      const best = found === null ? null : frameRects.current[plane]![found]!;
      if (!best || frame.w * frame.h < best.w * best.h) found = n;
    });
    return found;
  };
  // the frame under the pointer lights up and the cursor turns to a magnifier, except while painting
  const hoverFrame = (plane: Plane, event?: PointerEvent<HTMLDivElement>) => {
    const lesion = event && !painting && !event.buttons ? frameAt(plane, event.clientX, event.clientY) : null;
    els.current[plane]?.classList.toggle("viewer__canvas--frame", lesion !== null);
    (frameRects.current[plane] ?? []).forEach((_, n) => frameEls.current[`${plane}:${n}`]?.classList.toggle("viewer__frame-group--hover", n === lesion));
  };
  // fixed order in the side column: axial, sagittal, coronal without the main one
  const area = (plane: Plane) => (plane === main ? "main" : PLANES.filter((p) => p !== main).indexOf(plane) === 0 ? "first" : "second");
  const sets = useMemo(
    () =>
      Object.fromEntries(
        PLANES.map((plane) => {
          const extent = extents[plane];
          return [plane, { mask: new Set(extent?.slices), gaps: new Set(plane === main ? extent?.gaps : []), edited: new Set(extent?.edited) }];
        }),
      ) as Record<Plane, { mask: Set<number>; gaps: Set<number>; edited: Set<number> }>,
    [extents, main],
  );

  return (
    <div
      ref={rootEl}
      className={`viewer${single ? " viewer--single" : ""}${show3d ? " viewer--3d" : ""}`}
      style={single ? undefined : { gridTemplateColumns: `minmax(0, ${split ?? DEFAULT_SPLIT}fr) 8px minmax(0, ${1 - (split ?? DEFAULT_SPLIT)}fr)` }}
      // the brush paints in every view, so a stroke anywhere can change the mask
      onPointerDownCapture={() => {
        if (painting) editing.current = { changed: false };
      }}
      onContextMenu={(event) => event.preventDefault()}
    >
      {!single && (
        <div
          className="viewer__divider"
          role="separator"
          aria-orientation="vertical"
          title={t("viewer.divider")}
          onPointerDown={(event) => event.currentTarget.setPointerCapture(event.pointerId)}
          onPointerMove={(event) => {
            if (!event.currentTarget.hasPointerCapture(event.pointerId)) return;
            const box = rootEl.current!.getBoundingClientRect();
            const share = (event.clientX - box.left) / box.width;
            // pulled to the right edge, the side views give way to the single view
            if (share > 0.92) {
              event.currentTarget.releasePointerCapture(event.pointerId);
              setLayout((l) => ({ ...l, single: true, split: undefined }));
            } else setLayout((l) => ({ ...l, split: Math.max(0.3, Math.min(0.85, share)) }));
          }}
          onDoubleClick={() => setLayout((l) => ({ ...l, split: undefined }))}
        />
      )}
      {PLANES.map((plane, i) => {
        const isMain = plane === main;
        return (
          <section
            key={plane}
            className={isMain ? "viewer__well viewer__well--main" : "viewer__well"}
            style={{ gridArea: area(plane) }}
            aria-label={t(`viewer.planeLabel.${plane}`)}
            onPointerEnter={() => (hovered.current = plane)}
            onPointerLeave={() => (hovered.current = null)}
          >
            <header className="viewer__head">
              <b>{`${i + 1} · ${t(`viewer.plane.${plane}`)}`}</b>
              {slices[plane].count > 0 && (
                <span className="viewer__pos">
                  {t("viewer.position", { n: slices[plane].index + 1 })} <span>{t("viewer.positionOf", { n: slices[plane].count })}</span>
                </span>
              )}
              <span className="viewer__head-end">
                {isMain && (
                  <span className="viewer__zoom">
                    <span className="viewer__group">
                      <button type="button" className="viewer__step" aria-label={t("viewer.zoomOut")} title={t("viewer.zoomOutTitle")} onClick={() => zoomBy(0.8)}>
                        −
                      </button>
                      <input
                        type="range"
                        className="viewer__zoom-range"
                        style={{ "--fill": `${(zoomLevel / 3) * 100}%` } as CSSProperties}
                        min={0}
                        max={3}
                        step={0.05}
                        value={zoomLevel}
                        aria-label={t("viewer.zoomLabel")}
                        onChange={(event) => zoomTo(2 ** Number(event.target.value))}
                      />
                      <button type="button" className="viewer__step" aria-label={t("viewer.zoomIn")} title={t("viewer.zoomInTitle")} onClick={() => zoomBy(1.25)}>
                        +
                      </button>
                      <span className="viewer__zoom-value">{t("viewer.zoom", { n: formatOneDecimal(zoom ?? 1) })}</span>
                    </span>
                    <button type="button" className="viewer__head-btn" title={t("viewer.fitTitle")} disabled={zoom === null} onClick={fit}>
                      {t("viewer.fit")}
                    </button>
                  </span>
                )}
                {isMain && windowChanged && (
                  <button type="button" className="viewer__head-btn" title={t("viewer.windowRestoreTitle")} onClick={resetWindow}>
                    {t("viewer.windowRestore")}
                  </button>
                )}
                {!isMain && (
                  <button type="button" className="viewer__head-btn" title={t("viewer.makeMain", { key: i + 1 })} onClick={() => makeMain(plane)}>
                    <svg viewBox="0 0 16 16" aria-hidden="true">
                      <path d="M9.5 2.5h4v4 M13.5 2.5L9 7 M6.5 13.5h-4v-4 M2.5 13.5L7 9" />
                    </svg>
                    {i + 1}
                  </button>
                )}
              </span>
            </header>
            <div
              className="viewer__image"
              onPointerMove={(event) => hoverFrame(plane, event)}
              onPointerLeave={() => hoverFrame(plane)}
              // double click swaps planes, or brings the study's contrast back while adjusting it;
              // skipped while painting, where it would also lay two brush dots
              onDoubleClick={() => {
                if (painting || performance.now() - frameClickedAt.current < 500) return;
                if (windowing.current) return resetWindow();
                if (isMain) setLayout((l) => ({ ...l, single: !l.single }));
                else makeMain(plane);
              }}
            >
              {shown && (
                <SliceStrip
                  count={slices[plane].count}
                  current={slices[plane].index}
                  mask={sets[plane].mask}
                  gaps={sets[plane].gaps}
                  edited={sets[plane].edited}
                  big={isMain}
                  onPick={(index) => jumpIn(plane, index)}
                />
              )}
              <div
                ref={(element) => (els.current[plane] = element)}
                className={painting ? "viewer__canvas viewer__canvas--paint" : "viewer__canvas"}
                role="img"
                aria-label={t(`viewer.planeLabel.${plane}`)}
              />
              <div className="viewer__frames">
                <svg aria-hidden="true">
                  <g ref={(el) => (outlineEls.current[plane] = el)} className={drawing ? "viewer__outline viewer__outline--voxels" : "viewer__outline"}>
                    <path className="viewer__outline-casing" />
                    <path
                      className="viewer__outline-line"
                      stroke={css(maskState === "confirmed" ? LIGHT : PINK)}
                      fill={css(maskState === "confirmed" ? LIGHT : PINK)}
                      fillOpacity={drawing ? 0 : maskFill(maskState)}
                    />
                  </g>
                </svg>
              </div>
              {frames[plane]?.some(Boolean) && (
                <div className="viewer__frames">
                  <svg aria-hidden="true">
                    {frames[plane].map(
                      (shown, n) =>
                        shown && (
                          <g
                            key={n}
                            ref={(el) => {
                              frameEls.current[`${plane}:${n}`] = el;
                              const frame = frameRects.current[plane]?.[n];
                              if (el && frame) drawFrame(el, frame);
                            }}
                            onClick={() => openFrame(plane, n)}
                            onDoubleClick={(event) => event.stopPropagation()}
                          >
                            <rect className="viewer__frame-casing" rx={2} />
                            <rect className="viewer__frame" rx={2} />
                            <rect className="viewer__frame-hit" strokeWidth={FRAME_HIT_PX}>
                              <title>{t("viewer.toMask")}</title>
                            </rect>
                          </g>
                        ),
                    )}
                  </svg>
                </div>
              )}
              <span className="viewer__edge viewer__edge--start">{t(`viewer.edge.${plane}.start`)}</span>
              <span className="viewer__edge viewer__edge--end">{t(`viewer.edge.${plane}.end`)}</span>
            </div>
          </section>
        );
      })}

      {show3d && shown && showMask && <MaskView3D maskId={ids.mask} imageId={shownVolume} color={maskState === "confirmed" ? LIGHT : PINK} modelVoxels={modelVoxels} />}

      {(!shown || problem) && (
        <div className="viewer__status" role={problem ? "alert" : "status"}>
          {problem ? (
            <>
              <b>{t(`viewer.problem.${problem}`)}</b>
              {problem !== "no-study" && (
                <button type="button" className="btn" onClick={() => setAttempt((n) => n + 1)}>
                  {t("state.retry")}
                </button>
              )}
            </>
          ) : (
            t("viewer.loading")
          )}
        </div>
      )}
    </div>
  );
});

export default Viewer;
