import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";

import { canRetry, errorText } from "../api";
import Page from "../components/layout/Page";
import Panel from "../components/layout/Panel";
import { useToast } from "../components/Toast";
import { formatDate, formatDecimal, formatWhen } from "../format";
import { t } from "../i18n";
import { queryKeys } from "../queryKeys";
import ToolOptions, { RADIUS_MAX, RADIUS_MIN } from "../viewer/ToolOptions";
import Viewer, { type MaskInfo } from "../viewer/Viewer";
import Icon from "../viewer/icons";
import { usePreferences } from "../settings/preferences";
import { useViewerLayout } from "../viewer/layout";
import ViewerBar, { LayoutButton } from "../viewer/ViewerBar";
import ViewerToolRail from "../viewer/ViewerToolRail";
import ViewTabs from "../viewer/ViewTabs";
import type { BrushShape, Series, Tool } from "../viewer/types";
import { SegExportError } from "../viewer/segExport";
import { afterQuiet } from "../viewer/quiet";
import { useMaskEditor } from "../viewer/useMaskEditor";
import { approveCase, approveForm, approveMask, reopenCase, type FormPayload, type QueueEntry, type ReviewCase, unapproveForm, unapproveMask } from "./api";
import { useAuth } from "../auth/AuthProvider";
import { deleteDraft, loadDraft, saveDraft, type Draft } from "./draft";
import ApproveButton from "./ApproveButton";
import { fromExtraction } from "./report";
import FormPart from "./FormPart";
import MaskStrip from "./MaskStrip";
import ReportOriginal, { scanOf } from "./ReportOriginal";
import ReportPreview from "./ReportPreview";
import ReportRows, { rowId } from "./ReportRows";
import { answersWithout, blankForm, isManual, withLesion, withoutLesion } from "./manual";
import type { Extraction, WireSide } from "./extraction";
import { applyAnswers, caseGroups, conclusionGroup, fieldChecks, getAt, lesionGroup, lesionSummary, NO_ANSWERS, observationGroups, pathKey, waiting, type Answers, type Group, type Path, type Row } from "./rows";

const FULL_VIEW_KEY = "maria.review.fullView";
const UPCOMING = 4;
const TO_REVIEW = "/badania?filtr=to_review";
const VERIFIED_TODAY = "/badania?filtr=verified&dzis=1";

function readFullView() {
  try {
    return sessionStorage.getItem(FULL_VIEW_KEY) === "1";
  } catch {
    return false;
  }
}

interface Props {
  data: ReviewCase;
  queue: QueueEntry[];
}

export default function CaseReview({ data, queue }: Props) {
  const navigate = useNavigate();
  const location = useLocation();
  const queryClient = useQueryClient();
  const toast = useToast();
  // drafts belong to the person signed in (draft.ts)
  const owner = useAuth().user?.login ?? "";
  const mask = useMaskEditor();
  const undoMask = mask.undo;
  // looking comes first, so a case opens with the hand
  const [tool, setTool] = useState<Tool>("pan");
  const [preferred] = usePreferences();
  const [layout, setLayout] = useViewerLayout();
  const [show3d, setShow3d] = useState(false);
  const [series, setSeries] = useState<Series>(preferred.series);
  const [showMask, setShowMask] = useState(preferred.maskShown);
  const [showFrame, setShowFrame] = useState(preferred.frameShown);
  const [available, setAvailable] = useState<Series[]>(["post"]);
  const [brushShape, setBrushShape] = useState<BrushShape>("circle");
  const [brushRadius, setBrushRadius] = useState(5);
  const [gridMatch, setGridMatch] = useState(true);
  const [windowLevel, setWindowLevel] = useState<{ width: number; center: number } | null>(null);
  const [fullView, setFullView] = useState(readFullView);
  const [picking, setPicking] = useState(false);
  const [pickedId, setPickedId] = useState<string | null>(null);
  const [maskInfo, setMaskInfo] = useState<MaskInfo | null>(null);
  const [filling, setFilling] = useState(false);
  const resizeBrush = (radius: number) => setBrushRadius(Math.max(RADIUS_MIN, Math.min(RADIUS_MAX, radius)));

  // back to the list the case was opened from, or the cases waiting for verification
  const backTo = (location.state as { from?: string } | null)?.from ?? TO_REVIEW;

  const report = data.report;
  // a study without a report: the radiologist fills the form in, and can come back to it once saved
  const savedManual = isManual(report);
  const [manual, setManual] = useState<Extraction | null>(savedManual ? report!.result.data : null);
  const openedWith = useRef(manual);
  // a report attached meanwhile takes the place of a manual form
  const attached = data.reportPending || (!!report && !savedManual);
  const extraction = manual ?? (report?.result.status === "ok" ? report.result.data : null);
  const model = useMemo(() => (extraction ? fromExtraction(extraction) : null), [extraction]);
  const lesions = useMemo(() => model?.lesions ?? [], [model]);
  // each lesion: its own fields, then one group for each observation
  const groups = useMemo<Group[][]>(() => (extraction ? extraction.zmiany.map((_, i) => [lesionGroup(i), ...observationGroups(extraction, i)]) : []), [extraction]);
  // breasts and lymph nodes
  const studyGroups = useMemo<Group[]>(() => (extraction ? caseGroups(extraction) : []), [extraction]);
  const conclusionGroups = useMemo<Group[]>(() => (extraction ? [conclusionGroup()] : []), [extraction]);
  // parts stay open until folded by hand, also once confirmed
  const [studyOpen, setStudyOpen] = useState(true);
  const [conclusionOpen, setConclusionOpen] = useState(true);
  // sections of the form folded by hand, by group key
  const [folded, setFolded] = useState<ReadonlySet<string>>(new Set());
  const fold = (key: string, shut: boolean) =>
    setFolded((old) => {
      const next = new Set(old);
      if (shut) next.add(key);
      else next.delete(key);
      return next;
    });
  // every lesion in the report is confirmed before the case is verified
  const [current, setCurrent] = useState<number | null>(lesions[0]?.id ?? null);
  const [lesionOpen, setLesionOpen] = useState(true);
  // the report's header stays above the form and scrolls back to the report
  const formColumn = useRef<HTMLDivElement>(null);
  const reportBox = useRef<HTMLElement>(null);
  const [reportInView, setReportInView] = useState(true);
  const showLesion = (id: number) => {
    setCurrent(id);
    setLesionOpen(true);
  };
  // every answer in the form
  const [answers, setAnswers] = useState<Answers>(NO_ANSWERS);
  const [showOriginal, setShowOriginal] = useState(false);
  const originalOpen = useRef(false);
  originalOpen.current = showOriginal;

  // the case as it was left last time, if it was not approved
  const [restoredAt, setRestoredAt] = useState<string | null>(null);
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const draftLoaded = useRef(false);
  const pendingPatch = useRef<Draft["mask"]>(null);
  // only the radiologist's own changes save a draft, not putting the old one back
  const touched = useRef(false);
  const touch = () => (touched.current = true);

  const currentReport = extraction ? applyAnswers(extraction, answers.edits) : null;
  const indexOf = (id: number) => lesions.findIndex((l) => l.id === id);
  const index = current === null ? -1 : indexOf(current);

  const setEdit = (edits: Answers["edits"], path: Path, value: unknown) => {
    const key = pathKey(path);
    if (JSON.stringify(getAt(extraction, path) ?? null) === JSON.stringify(value ?? null)) delete edits[key];
    else edits[key] = value;
  };
  const answer = (row: Row, values: unknown[] | null, confirm: boolean) => {
    if (!extraction) return;
    touch();
    setAnswers((a) => {
      const edits = { ...a.edits };
      if (values) row.paths.forEach((path, i) => setEdit(edits, path, values[i]));
      const keys = row.paths.map(pathKey);
      return { ...a, edits, confirmed: confirm ? [...new Set([...a.confirmed, ...keys])] : a.confirmed };
    });
  };
  // back to the model's value, waiting again
  const restore = (row: Row) => {
    touch();
    const keys = row.paths.map(pathKey);
    setAnswers((a) => {
      const edits = { ...a.edits };
      keys.forEach((key) => delete edits[key]);
      return { ...a, edits, confirmed: a.confirmed.filter((k) => !keys.includes(k)) };
    });
  };
  const add = (row: Row) => {
    touch();
    setAnswers((a) => ({ ...a, added: [...new Set([...a.added, row.key])] }));
  };

  const openManual = () => {
    touch();
    setManual(blankForm());
    setStudyOpen(true);
  };
  const cancelManual = () => {
    if (!window.confirm(t("manual.cancelConfirm"))) return;
    touch();
    setManual(null);
    setAnswers(NO_ANSWERS);
    setCurrent(null);
  };
  const addLesion = (side: WireSide) => {
    if (!manual) return;
    touch();
    const added = withLesion(manual, side);
    setManual(added.form);
    // the side was just picked, so it doesn't wait
    const key = pathKey(["zmiany", manual.zmiany.length, "strona"]);
    setAnswers((a) => ({ ...a, confirmed: [...a.confirmed, key] }));
    showLesion(added.id);
    takeFormBack();
  };
  const removeLesion = (i: number) => {
    if (!manual || !window.confirm(t("manual.lesion.removeConfirm", { n: i + 1 }))) return;
    touch();
    const left = withoutLesion(manual, i);
    setManual(left);
    setAnswers((a) => answersWithout(a, i));
    // a complete form stays complete, so it is just sent again
    setCurrent(left.zmiany[Math.min(i, left.zmiany.length - 1)]?.id ?? null);
  };

  const waitingIn = (list: Group[]) => (extraction && currentReport ? list.flatMap((g) => waiting(g, extraction, currentReport, answers)) : []);
  const waitingOf = (i: number) => waitingIn(groups[i]);
  const studyWaiting = waitingIn(studyGroups);
  const conclusionWaiting = waitingIn(conclusionGroups);
  // in the order on screen: the study, the lesions, the conclusion
  const openFields = [
    ...studyWaiting.map((row) => ({ id: null, row })),
    ...lesions.flatMap((l, i) => waitingOf(i).map((row) => ({ id: l.id, row }))),
    ...conclusionWaiting.map((row) => ({ id: null, row })),
  ];
  const currentOpen = index < 0 ? [] : waitingOf(index);
  const complete = lesions.filter((_, i) => !waitingOf(i).length).map((l) => l.id);
  const confirmRows = (rows: Row[]) => {
    touch();
    const keys = rows.flatMap((row) => row.paths.map(pathKey));
    setAnswers((a) => ({ ...a, confirmed: [...new Set([...a.confirmed, ...keys])] }));
  };
  // just the lesion on screen
  const confirmAll = () => confirmRows(currentOpen);

  // sent once every lesion is answered
  const formPayload = useRef<() => FormPayload | undefined>(() => undefined);
  formPayload.current = () => {
    if (!extraction || !currentReport) return undefined;
    return { report: currentReport, fields: fieldChecks([...studyGroups, ...groups.flat(), ...conclusionGroups], extraction, currentReport, answers) };
  };
  // edits that all ended up undone or restored leave the model's mask as it was
  const corrected = mask.state === "corrected" && (maskInfo?.edited ?? 1) > 0;
  // approved on its own, the mask is locked; the case still waits for the form
  const [maskApproved, setMaskApproved] = useState(data.maskApproved);
  const locked = maskApproved !== null;
  const lockedRef = useRef(locked);
  lockedRef.current = locked || show3d;

  // the queue is ordered least certain first; the next case is the first other one unless picked
  const remaining = queue.filter((q) => q.studyId !== data.studyId);
  const next = remaining.find((q) => q.studyId === pickedId) ?? remaining[0] ?? null;

  useEffect(() => {
    try {
      sessionStorage.setItem(FULL_VIEW_KEY, fullView ? "1" : "0");
    } catch {
      // the mode just won't be remembered
    }
  }, [fullView]);

  const goOn = () => navigate(next ? `/weryfikacja/${next.studyId}` : VERIFIED_TODAY, { state: { from: backTo } });

  // the last save the backend didn't take
  const [failed, setFailed] = useState<{ reason: string; retry: (() => void) | null } | null>(null);
  const fail = (error: unknown, again: () => void) => {
    // a mask that could not be written as a SEG is not sent at all, and trying again would not help
    const reason = error instanceof SegExportError ? t(`review.mask.export.${error.kind}`) : errorText(error);
    const retry = !(error instanceof SegExportError) && canRetry(error) ? again : null;
    setFailed({ reason, retry });
    toast(t("review.saveFailedToast", { n: data.studyNumber, reason }), retry ? { label: t("review.retry"), onClick: retry } : undefined);
  };
  const save = (send: () => Promise<void>, done?: () => void) =>
    send().then(
      () => {
        setFailed(null);
        done?.();
        queryClient.invalidateQueries({ queryKey: queryKeys.studies });
      },
      (error: unknown) => fail(error, () => save(send, done)),
    );
  const saveRef = useRef(save);
  saveRef.current = save;

  const approveMaskNow = useMutation({
    mutationFn: async () => {
      if (!corrected) return approveMask(data.studyId, { mask: "confirmed", edits: mask.edits });
      // the correction itself goes as a DICOM SEG on the pre phase (ADR 0004); if it cannot be written
      // nothing is sent and the doctor's edits stay on screen and in the draft
      const seg = mask.viewer.current?.exportSeg();
      if (!seg) throw new SegExportError("no-reference");
      return approveMask(data.studyId, { mask: "corrected", edits: mask.edits }, seg);
    },
    onSuccess: () => {
      touch();
      setMaskApproved(corrected ? "corrected" : "confirmed");
      setTool((current) => (current === "pan" || current === "window" ? current : "pan"));
      queryClient.invalidateQueries({ queryKey: queryKeys.studies });
      // when the form is done too, the case is verified and that toast says it
      setFailed(null);
      if (openFields.length) toast(t("review.mask.approvedToast", { n: data.studyNumber }));
    },
    onError: (error) => fail(error, () => approveMaskNow.mutate()),
  });
  const unapproveMaskNow = useMutation({
    mutationFn: () => unapproveMask(data.studyId),
    onSuccess: () => {
      touch();
      setMaskApproved(null);
      setFailed(null);
      queryClient.invalidateQueries({ queryKey: queryKeys.studies });
    },
    onError: (error) => fail(error, () => unapproveMaskNow.mutate()),
  });

  // sent again after any later change
  const sentFor = useRef<string | null>(null);
  // the backend has a manual form of this study
  const [stored, setStored] = useState(savedManual);
  const completeKey = `${complete.join(",")}|${JSON.stringify(answers)}`;
  function takeFormBack() {
    if (sentFor.current === null) return;
    sentFor.current = null;
    save(() => unapproveForm(data.studyId));
  }
  // these fields wait again; corrections stay
  function unconfirm(list: Group[]) {
    touch();
    const keys = list.flatMap((g) => g.rows.flatMap((r) => r.paths.map(pathKey)));
    setAnswers((a) => ({ ...a, confirmed: a.confirmed.filter((k) => !keys.includes(k)) }));
    takeFormBack();
  }
  const unconfirmLesion = () => index >= 0 && unconfirm(groups[index]);
  useEffect(() => {
    if (!extraction || (manual && attached) || openFields.length || sentFor.current === completeKey) return;
    sentFor.current = completeKey;
    const payload = formPayload.current()!;
    saveRef.current(
      () => approveForm(data.studyId, payload),
      () => manual && setStored(true),
    );
  }, [extraction, manual, attached, openFields.length, completeKey, data.studyId]);
  // the case came from the cache first, or someone else has saved the form meanwhile
  useEffect(() => {
    if (!savedManual) return;
    setStored(true);
    if (manual) return;
    const saved = report!.result.data;
    openedWith.current = saved;
    setManual(saved);
    setCurrent(saved?.zmiany[0]?.id ?? null);
  }, [savedManual, manual, report]);
  useEffect(() => {
    if (!manual || !attached) return;
    touched.current = true;
    sentFor.current = null;
    setManual(null);
    setAnswers(NO_ANSWERS);
    setCurrent(report?.result.data?.zmiany[0]?.id ?? null);
    toast(t("manual.reportArrived"));
  }, [manual, attached, report, toast]);

  // verified = the mask approved and every field confirmed, in either order; leaving keeps it
  const verified = maskApproved !== null && openFields.length === 0;
  const wasVerified = useRef(verified);
  // a manual form was started in a case verified on its mask alone
  const paused = useRef(false);
  useEffect(() => {
    if (maskApproved === null) paused.current = false;
    if (verified === wasVerified.current) return;
    wasVerified.current = verified;
    if (verified && !manual && paused.current) {
      // the form was given up: the case is as the backend has it
      paused.current = false;
    } else if (verified) {
      const payload = { mask: maskApproved ?? "confirmed", edits: mask.edits, ...formPayload.current() };
      // the draft goes only once the backend has the case
      saveRef.current(
        () => approveCase(data.studyId, payload),
        () => {
          deleteDraft(owner, data.studyId);
          toast(t("review.verifiedToast", { n: data.studyNumber }), { label: t("review.openOverview"), to: `/badania/${data.studyId}` });
        },
      );
    } else if (!manual || stored) {
      saveRef.current(() => reopenCase(data.studyId));
    } else {
      // starting a manual form doesn't take back a mask that is already approved
      paused.current = true;
    }
  }, [verified, manual, stored, owner, data.studyId, data.studyNumber, maskApproved, mask.edits, toast]);

  const nextRef = useRef(() => {});
  nextRef.current = goOn;

  const showOpenField = () => {
    const first = openFields[0];
    setFullView(false);
    const group = first && [...studyGroups, ...groups.flat(), ...conclusionGroups].find((g) => g.rows.some((r) => r.key === first.row.key));
    if (first && first.id !== null) showLesion(first.id);
    else if (group && conclusionGroups.includes(group)) setConclusionOpen(true);
    else if (first) setStudyOpen(true);
    if (group) fold(group.set?.key ?? group.key, false);
    // the form comes back on the next render
    requestAnimationFrame(() => {
      const row = first && document.getElementById(rowId(first.row));
      row?.scrollIntoView({ block: "center" });
      row?.querySelector<HTMLElement>("input, button")?.focus();
    });
  };

  const togglePicking = useCallback((open: boolean) => setPicking(open), []);

  const fillRef = useRef(() => {});
  fillRef.current = async () => {
    if (filling || !maskInfo?.gaps.length) return;
    setFilling(true);
    const done = await mask.viewer.current?.interpolate();
    setFilling(false);
    if (done === false) toast(t("viewer.fillFailed"));
  };

  const restoreSliceRef = useRef(() => {});
  restoreSliceRef.current = () => {
    if (mask.viewer.current?.restoreSlice()) toast(t("viewer.sliceRestored"));
  };

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (originalOpen.current || (event.target as HTMLElement).matches("input, select, textarea")) return;
      const mod = event.metaKey || event.ctrlKey;
      if (mod && event.key === "Enter") return nextRef.current();
      if (mod && event.key.toLowerCase() === "z") {
        event.preventDefault();
        return !lockedRef.current && undoMask();
      }
      if (mod || event.altKey) return;
      const tools: Record<string, Tool> = { b: "brush", t: "threshold", e: "eraser", p: "pan", w: "window" };
      const painting = ["b", "t", "e", "i", "r"].includes(event.key);
      if (painting && lockedRef.current) return;
      if (tools[event.key]) setTool(tools[event.key]);
      else if (event.key === "m") setShowMask((s) => !s);
      else if (event.key === "o") setShowFrame((s) => !s);
      else if (event.key === "s") setBrushShape((s) => (s === "circle" ? "sphere" : "circle"));
      else if (event.key === "[" || event.key === "]") setBrushRadius((r) => Math.max(RADIUS_MIN, Math.min(RADIUS_MAX, r + (event.key === "]" ? 1 : -1))));
      else if (event.key === "f") setFullView(true);
      else if (event.key === "i") fillRef.current();
      else if (event.key === "r") restoreSliceRef.current();
      else if (event.key === "n") setPicking((open) => !open);
      else if (event.key === "Escape") {
        setPicking(false);
        setFullView(false);
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [undoMask]);

  const attachedRef = useRef(attached);
  attachedRef.current = attached;
  useEffect(() => {
    let cancelled = false;
    loadDraft(owner, data.studyId).then((draft) => {
      if (cancelled) return;
      draftLoaded.current = true;
      // answers to a manual form mean nothing in the report attached since
      const outdated = !!draft?.manual && attachedRef.current;
      if (!draft || ((!draft.answers || outdated) && !draft.mask)) return;
      // older drafts have no added fields
      if (draft.manual && !outdated) {
        setManual(draft.manual);
        setCurrent(draft.manual.zmiany[0]?.id ?? null);
      }
      if (draft.answers && !outdated) setAnswers({ edits: draft.answers.edits ?? {}, confirmed: draft.answers.confirmed ?? [], added: draft.answers.added ?? [] });
      pendingPatch.current = draft.mask;
      setRestoredAt(draft.savedAt);
    });
    return () => {
      cancelled = true;
    };
  }, [owner, data.studyId]);

  // the mask part waits for the images and the model's mask to be on screen
  useEffect(() => {
    const patch = pendingPatch.current;
    if (!maskInfo || !patch) return;
    pendingPatch.current = null;
    if (mask.viewer.current?.applyPatch(patch)) mask.addEdit();
  }, [maskInfo, mask]);

  // saved in a quiet moment after every change; nothing left to keep removes the draft
  useEffect(() => {
    if (!draftLoaded.current || !touched.current) return;
    return afterQuiet(async () => {
      // an approved mask is saved for real, so the draft keeps only the form
      const patch = locked ? null : (mask.viewer.current?.getPatch() ?? null);
      const formLeft = Object.keys(answers.edits).length || answers.confirmed.length || answers.added.length || manual !== openedWith.current;
      if (!patch && !formLeft) {
        await deleteDraft(owner, data.studyId);
        setSavedAt(null);
      } else {
        setSavedAt(await saveDraft(owner, data.studyId, { answers, mask: patch, ...(manual && { manual }) }));
      }
      setRestoredAt(null);
    }, 800);
  }, [owner, data.studyId, answers, manual, maskInfo, mask.viewer, locked]);

  function discardDraft() {
    deleteDraft(owner, data.studyId);
    setAnswers(NO_ANSWERS);
    setManual(openedWith.current);
    if (manual) setCurrent(openedWith.current?.zmiany[0]?.id ?? null);
    mask.restoreModel();
    touched.current = false;
    setRestoredAt(null);
    setSavedAt(null);
  }

  return (
    <Page
      back={{ to: backTo, label: t("review.backToQueue") }}
      context={
        <>
          <div className="banner__group">
            <Value label={t("review.patient")} strong>
              {data.patientId}
            </Value>
            <Value label={t("review.ageLabel")}>{data.age ?? "—"}</Value>
          </div>
          <div className="banner__group">
            <Value label={t("review.case")} strong>
              #{data.studyNumber}
            </Value>
            <Value label={t("review.study")}>{data.description}</Value>
            <Value label={t("review.date")}>{formatDate(data.studyDate)}</Value>
            <Value label={t("review.uncertainty")} strong>
              {formatDecimal(data.uncertainty)}
            </Value>
          </div>
        </>
      }
      actions={
        <>
          {restoredAt ? (
            <span className="draft-note">
              {t("review.draft.restored")} <b>{formatWhen(restoredAt)}</b>
              <button type="button" className="link" onClick={discardDraft}>
                {t("review.draft.discard")}
              </button>
            </span>
          ) : (
            savedAt && <span className="muted">{t("review.draft.saved", { when: formatWhen(savedAt) })}</span>
          )}
          <ApproveButton
            waiting={{ mask: maskApproved === null, fields: openFields.length }}
            failed={failed}
            onShowMask={() => document.querySelector<HTMLButtonElement>(".mask-strip .btn")?.focus()}
            onShowFields={showOpenField}
            next={next}
            upcoming={remaining.slice(0, UPCOMING)}
            total={remaining.length}
            open={picking}
            onOpen={togglePicking}
            onPickNext={(entry) => setPickedId(entry.studyId)}
            onNext={goOn}
          />
        </>
      }
    >
      <div className={fullView ? "review review--full" : "review"}>
        <section className="review__view" aria-label={t("viewer.image")}>
          <ViewerToolRail
            tool={tool === "threshold" && !gridMatch ? "brush" : tool}
            onTool={setTool}
            locked={locked}
            onUndo={() => (touch(), mask.undo())}
            canUndo={mask.edits > 0}
            thresholdOk={gridMatch}
            canFill={!!maskInfo?.gaps.length}
            filling={filling}
            onFill={() => fillRef.current()}
            canRestoreSlice={!!maskInfo?.currentEdited}
            onRestoreSlice={() => restoreSliceRef.current()}
            show3d={show3d}
          >
            <ViewTabs show3d={show3d} onShow3d={setShow3d} />
          </ViewerToolRail>
          <div className="review__viewer">
            <ViewerBar
              series={series}
              onSeries={setSeries}
              available={available}
              show3d={show3d}
              corner={
                <>
                  {!show3d && <LayoutButton layout={layout} onLayout={setLayout} />}
                  {!fullView && (
                    <button type="button" title={t("review.hideForm")} aria-label={t("review.hideForm")} onClick={() => setFullView(true)}>
                      <Icon name="hideSide" />
                    </button>
                  )}
                </>
              }
            >
              <ToolOptions
                tool={tool}
                shape={brushShape}
                onShape={setBrushShape}
                radius={brushRadius}
                onRadius={resizeBrush}
                window={windowLevel}
                onResetWindow={() => mask.viewer.current?.resetWindow()}
              />
            </ViewerBar>
            <Viewer
              ref={mask.viewer}
              studyUid={data.studyUid}
              roles={data.segmentation?.series}
              mask={data.mask}
              series={series}
              maskState={locked ? "confirmed" : corrected ? "corrected" : "proposed"}
              showMask={showMask}
              tool={tool === "threshold" && !gridMatch ? "brush" : tool}
              editable={!locked}
              maskFrame={showFrame}
              brushShape={brushShape}
              brushRadius={brushRadius}
              onEdit={() => (touch(), mask.addEdit())}
              onSeriesFound={(found) => {
                setAvailable(found);
                // the preferred series may be missing from this study
                if (!found.includes(series)) setSeries("post");
              }}
              onGridMatch={setGridMatch}
              onWindow={setWindowLevel}
              onMaskInfo={setMaskInfo}
              layout={layout}
              onLayout={setLayout}
              show3d={show3d}
            />
            <MaskStrip
              corrected={corrected}
              approved={locked}
              empty={!data.mask}
              pending={approveMaskNow.isPending || unapproveMaskNow.isPending}
              onApprove={() => approveMaskNow.mutate()}
              onUnapprove={() => unapproveMaskNow.mutate()}
              edited={maskInfo?.edited ?? 0}
              gaps={maskInfo?.gaps ?? []}
              version={data.segmentationVersion}
              onGoTo={(index) => {
                setShow3d(false);
                mask.viewer.current?.goToSlice(index);
              }}
              onFill={() => fillRef.current()}
              onRestore={() => (touch(), mask.restoreModel())}
              showMask={showMask}
              onToggleMask={() => setShowMask((s) => !s)}
              showFrame={showFrame}
              onToggleFrame={() => setShowFrame((s) => !s)}
            />
          </div>
        </section>

        {fullView ? (
          <button type="button" className="review__form-tab" title={t("review.showForm")} onClick={() => setFullView(false)}>
            <Icon name="showSide" />
            <span>{t("review.formTab")}</span>
            {extraction && <b>{openFields.length ? t("review.left", { n: openFields.length }) : t("review.formConfirmed")}</b>}
          </button>
        ) : (
          <section className="review__form" aria-label={t("review.form")}>
            <div
              ref={formColumn}
              className="review__form-body"
              onScroll={(event) => setReportInView(event.currentTarget.scrollTop < (reportBox.current?.offsetHeight ?? 0) - 10)}
            >
              <h2 className="review__report-head">
                <button type="button" className="panel__header" onClick={() => formColumn.current?.scrollTo({ top: 0, behavior: "smooth" })}>
                  <span className={reportInView ? "chevron chevron--open" : "chevron"} aria-hidden="true" />
                  {t("review.report")}
                </button>
              </h2>
              <section ref={reportBox} className="panel" aria-label={t("review.report")}>
                <div className="review__section">
                  {manual ? (
                    <div className="empty-box">
                      <b>{t("manual.title")}</b>
                      {t(stored ? "manual.saved" : "manual.body")}
                      {!stored && (
                        <>
                          <br />
                          <button type="button" className="btn" onClick={cancelManual}>
                            {t("manual.cancel")}
                          </button>
                        </>
                      )}
                    </div>
                  ) : report ? (
                    <>
                      <ReportPreview report={report} onOpen={() => setShowOriginal(true)} />
                      {report.result.status === "error" && (
                        <p className="review__error">
                          {t("review.original.failed")}
                          {report.result.error && `: ${report.result.error}`}
                        </p>
                      )}
                    </>
                  ) : data.reportPending ? (
                    <div className="empty-box">
                      <b>{t("review.original.pending")}</b>
                      {t("review.original.pendingBody")}
                    </div>
                  ) : (
                    <div className="empty-box">
                      <b>{t("review.noReport")}</b>
                      {t("review.noReportBody")}
                      <br />
                      <Link className="btn" to={`/badania?badanie=${data.studyId}`}>
                        {t("review.attachReport")}
                      </Link>
                      <button type="button" className="btn" onClick={openManual}>
                        {t("manual.start")}
                      </button>
                    </div>
                  )}
                </div>
              </section>
              <Panel
                className="review__form-panel"
                title={
                  data.extractionVersion ? <span title={t("review.extractionVersion", { v: data.extractionVersion })}>{t("review.form")}</span> : t("review.form")
                }
                aux={
                  !extraction
                    ? t("review.formWaitsAux")
                    : openFields.length
                      ? t("review.left", { n: openFields.length })
                      : t("review.formConfirmed")
                }
              >
                {extraction && currentReport && (
                  <FormPart
                    title={t("row.section.case")}
                    state={studyWaiting.length ? t("study.waiting", { n: studyWaiting.length }) : t("rows.checked")}
                    open={studyOpen}
                    onToggle={() => setStudyOpen(!studyOpen)}
                  >
                    <ReportRows
                      sections={studyGroups.map((group) => ({ group, band: true }))}
                      original={extraction}
                      current={currentReport}
                      answers={answers}
                      side={null}
                      onAnswer={answer}
                      onRestore={restore}
                      onAdd={add}
                      folded={folded}
                      onFold={fold}
                      manual={!!manual}
                    />
                    <div className="part__foot">
                      {studyWaiting.length ? (
                        <button type="button" className="btn btn--confirm" onClick={() => confirmRows(studyWaiting)}>
                          {t("study.confirm")}
                        </button>
                      ) : (
                        <button type="button" className="btn" title={t("study.unconfirmTitle")} onClick={() => unconfirm(studyGroups)}>
                          {t("review.unconfirmLesion")}
                        </button>
                      )}
                    </div>
                  </FormPart>
                )}
                {!extraction ? (
                  <div className="review__section">
                    <div className="empty-box">{t(data.reportPending ? "review.formWaitsRead" : "review.formWaits")}</div>
                  </div>
                ) : index < 0 ? (
                  <FormPart title={t("review.lesions")} state={t(manual ? "manual.lesions.none" : "review.lesions.none")} open={lesionOpen} onToggle={() => setLesionOpen(!lesionOpen)}>
                    <p className="part__empty">{t(manual ? "manual.lesions.empty" : "review.original.noLesions")}</p>
                    {manual && <AddLesion onAdd={addLesion} />}
                  </FormPart>
                ) : (
                  currentReport && (
                    <FormPart
                      title={lesions.length > 1 ? t("review.lesion.of", { n: index + 1, total: lesions.length }) : t("row.section.lesion", { n: 1 })}
                      summary={lesionSummary(currentReport, index)}
                      state={currentOpen.length ? t("study.waiting", { n: currentOpen.length }) : t("rows.checked")}
                      open={lesionOpen}
                      onToggle={() => setLesionOpen(!lesionOpen)}
                      aside={
                        lesions.length > 1 && (
                          <span className="part__arrows">
                            <button type="button" className="part__arrow" aria-label={t("review.lesion.prev")} disabled={index === 0} onClick={() => showLesion(lesions[index - 1].id)}>
                              ‹
                            </button>
                            <button
                              type="button"
                              className="part__arrow"
                              aria-label={t("review.lesion.next")}
                              disabled={index === lesions.length - 1}
                              onClick={() => showLesion(lesions[index + 1].id)}
                            >
                              ›
                            </button>
                          </span>
                        )
                      }
                    >
                      <ReportRows
                        sections={groups[index].map((group, k) => ({ group, band: k > 0 }))}
                        original={extraction}
                        current={currentReport}
                        answers={answers}
                        side={currentReport.zmiany[index].strona}
                        onAnswer={answer}
                        onRestore={restore}
                        onAdd={add}
                        folded={folded}
                        onFold={fold}
                        manual={!!manual}
                      />
                      <div className="part__foot">
                        {manual && (
                          <button type="button" className="btn" onClick={() => removeLesion(index)}>
                            {t("manual.lesion.remove", { n: index + 1 })}
                          </button>
                        )}
                        {currentOpen.length ? (
                          <button type="button" className="btn btn--confirm" onClick={confirmAll}>
                            {t("review.confirmLesion", { n: index + 1 })}
                          </button>
                        ) : (
                          <button type="button" className="btn" title={t("review.unconfirmLesionTitle")} onClick={unconfirmLesion}>
                            {t("review.unconfirmLesion")}
                          </button>
                        )}
                      </div>
                      {manual && <AddLesion onAdd={addLesion} />}
                    </FormPart>
                  )
                )}
                {extraction && currentReport && (
                  <FormPart
                    title={t("row.section.conclusion")}
                    state={conclusionWaiting.length ? t("study.waiting", { n: conclusionWaiting.length }) : t("rows.checked")}
                    open={conclusionOpen}
                    onToggle={() => setConclusionOpen(!conclusionOpen)}
                  >
                    <ReportRows
                      sections={conclusionGroups.map((group) => ({ group, band: false }))}
                      original={extraction}
                      current={currentReport}
                      answers={answers}
                      side={null}
                      onAnswer={answer}
                      onRestore={restore}
                      onAdd={add}
                      folded={folded}
                      onFold={fold}
                      manual={!!manual}
                    />
                    <div className="part__foot">
                      {conclusionWaiting.length ? (
                        <button type="button" className="btn btn--confirm" onClick={() => confirmRows(conclusionWaiting)}>
                          {t("conclusion.confirm")}
                        </button>
                      ) : (
                        <button type="button" className="btn" title={t("conclusion.unconfirmTitle")} onClick={() => unconfirm(conclusionGroups)}>
                          {t("review.unconfirmLesion")}
                        </button>
                      )}
                    </div>
                  </FormPart>
                )}
              </Panel>
            </div>
          </section>
        )}
      </div>
      {report && !manual && (
        <ReportOriginal
          scan={scanOf(report)}
          open={showOriginal}
          onClose={() => setShowOriginal(false)}
          lesion={
            index < 0
              ? null
              : {
                  number: index + 1,
                  quotes: lesions[index].observations.map((o) => o.quote),
                }
          }
          onPrev={index > 0 ? () => setCurrent(lesions[index - 1].id) : undefined}
          onNext={index >= 0 && index < lesions.length - 1 ? () => setCurrent(lesions[index + 1].id) : undefined}
        />
      )}
    </Page>
  );
}

// the side comes first: a lesion without one can't be saved
function AddLesion({ onAdd }: { onAdd: (side: WireSide) => void }) {
  return (
    <div className="part__add">
      <button type="button" className="link" onClick={() => onAdd("prawa")}>
        + {t("manual.lesion.addRight")}
      </button>
      <button type="button" className="link" onClick={() => onAdd("lewa")}>
        + {t("manual.lesion.addLeft")}
      </button>
    </div>
  );
}

// a label above its value, as in the case banner
function Value({ label, strong, children }: { label: string; strong?: boolean; children: ReactNode }) {
  return (
    <div className="banner__value">
      <small>{label}</small>
      {strong ? <b>{children}</b> : <span>{children}</span>}
    </div>
  );
}
