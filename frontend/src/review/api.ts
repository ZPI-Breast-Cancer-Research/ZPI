import { api, request } from "../api";
import { mockDelay, mockStudyUid, MOCK_API } from "../mock";
import { record } from "../settings/audit";
import type { SegRef } from "../viewer/types";
import { isCaseReport, type CaseReport, type Extraction } from "./extraction";
import type { FieldCheck } from "./rows";

export interface QueueEntry {
  studyId: string;
  studyNumber: string;
  studyDate: string | null;
  uncertainty: number | null;
}

export interface SegmentationInfo {
  // roles as in workers/segmentation/channels.py
  series: { pre: string | null; post1: string | null; post2: string | null } | null;
}

// what the review screen can say about the mask (review_case_detail); null alone does not mean "nothing found"
export type MaskState = "processing" | "failed" | "unavailable" | "empty" | "ready";
// why the segmentation failed (backend segmentation/failures.py)
export type MaskFailure = "incomplete" | "ambiguous" | "geometry" | "pacs" | "other";

export interface ReviewCase {
  studyId: string;
  studyNumber: string;
  patientId: string;
  age: number | null;
  studyDate: string | null;
  description: string | null;
  uncertainty: number | null;
  segmentationVersion: string;
  extractionVersion: string | null;
  studyUid: string | null;
  mask: SegRef | null;
  maskState: MaskState;
  maskFailure: MaskFailure | null;
  report: CaseReport | null;
  reportPending: boolean;
  segmentation: SegmentationInfo | null;
  measurements: { volume: number | null; size: number | null; sizeInReport: number | null };
  // the mask was approved on its own; the case still waits for the form
  maskApproved: "confirmed" | "corrected" | null;
}

// the approved report in the worker's schema, plus the check of each field
export interface FormPayload {
  report: Extraction;
  // "zmiany.0.obserwacje.1.brzeg" → confirmed, corrected or unverified
  fields: Record<string, FieldCheck>;
}

export interface ApprovalPayload extends Partial<FormPayload> {
  mask: "confirmed" | "corrected";
  edits: number;
}

const mockQueue = (): QueueEntry[] =>
  [0.71, 0.66, 0.62, 0.58, 0.55].map((uncertainty, i) => ({
    studyId: `s${i + 1}`,
    studyNumber: String(i + 1).padStart(4, "0"),
    studyDate: `2026-10-${String(26 - i).padStart(2, "0")}`,
    uncertainty,
  }));


const approved = new Set<string>();
const masksApproved = new Map<string, "confirmed" | "corrected">();
const formsApproved = new Set<string>();

function label(studyId: string) {
  return `#${mockQueue().find((entry) => entry.studyId === studyId)?.studyNumber ?? studyId}`;
}

export function reviewProgress(studyId: string) {
  if (MOCK_API) {
    return { mask: masksApproved.get(studyId) ?? null, form: formsApproved.has(studyId), done: approved.has(studyId) };
  }
  return { mask: null, form: false, done: false };
}

// least certain first, the order verification follows
export async function fetchQueue(): Promise<QueueEntry[]> {
  if (MOCK_API) {
    return mockDelay(mockQueue().filter((entry) => !approved.has(entry.studyId)).sort((a, b) => (b.uncertainty ?? 0) - (a.uncertainty ?? 0)));
  }
  const { data } = await request(api.get<QueueEntry[]>("/api/review/queue/"));
  return data;
}

export async function fetchCase(studyId: string): Promise<ReviewCase> {
  if (MOCK_API) {
    const queue = mockQueue();
    const index = Math.max(0, queue.findIndex((q) => q.studyId === studyId));
    const entry = queue[index];
    const studyUid = await mockStudyUid(index);
    const noReport = studyId === "s5";
    return mockDelay({
      studyId: entry.studyId,
      studyNumber: entry.studyNumber,
      patientId: `P-${String(101 + (Number(entry.studyNumber) - 1) * 7).padStart(4, "0")}`,
      age: null,
      studyDate: entry.studyDate,
      description: "MR piersi z kontrastem",
      uncertainty: entry.uncertainty,
      segmentationVersion: "7",
      extractionVersion: noReport ? null : "3",
      studyUid,
      mask: null,
      maskState: "empty",
      maskFailure: null,
      report: null,
      reportPending: false,
      segmentation: { series: null },
      measurements: { volume: null, size: null, sizeInReport: null },
      maskApproved: masksApproved.get(studyId) ?? null,
    });
  }
  const { data } = await request(api.get<ReviewCase>(`/api/review/cases/${studyId}/`));
  const ready = isCaseReport(data.report);
  return { ...data, report: ready ? data.report : null, reportPending: !ready && !!data.report, segmentation: data.segmentation ?? null };
}

export async function approveCase(studyId: string, payload: ApprovalPayload): Promise<void> {
  if (MOCK_API) {
    approved.add(studyId);
    if (!masksApproved.has(studyId)) masksApproved.set(studyId, payload.mask);
    formsApproved.add(studyId);
    record("mask_approved", label(studyId));
    record("form_approved", label(studyId));
    return mockDelay(undefined, 400);
  }
  await request(api.post(`/api/review/cases/${studyId}/approve/`, payload));
}

// the mask on its own; the case stays in the queue for its form
export async function approveMask(studyId: string, payload: Pick<ApprovalPayload, "mask" | "edits">): Promise<void> {
  if (MOCK_API) {
    masksApproved.set(studyId, payload.mask);
    record("mask_approved", label(studyId));
    return mockDelay(undefined, 300);
  }
  await request(api.post(`/api/review/cases/${studyId}/approve-mask/`, payload));
}

// back in the queue when its mask approval is taken back
export async function reopenCase(studyId: string): Promise<void> {
  if (MOCK_API) {
    approved.delete(studyId);
    return mockDelay(undefined, 200);
  }
  await request(api.post(`/api/review/cases/${studyId}/reopen/`));
}

export async function unapproveMask(studyId: string): Promise<void> {
  if (MOCK_API) {
    masksApproved.delete(studyId);
    record("mask_unapproved", label(studyId));
    return mockDelay(undefined, 200);
  }
  await request(api.post(`/api/review/cases/${studyId}/unapprove-mask/`));
}

// called when every field is confirmed or corrected; the form needs no button of its own
export async function approveForm(studyId: string, payload: FormPayload): Promise<void> {
  if (MOCK_API) {
    formsApproved.add(studyId);
    record("form_approved", label(studyId));
    return mockDelay(undefined, 200);
  }
  await request(api.post(`/api/review/cases/${studyId}/approve-form/`, payload));
}

export async function unapproveForm(studyId: string): Promise<void> {
  if (MOCK_API) {
    formsApproved.delete(studyId);
    record("form_unapproved", label(studyId));
    return mockDelay(undefined, 200);
  }
  await request(api.post(`/api/review/cases/${studyId}/unapprove-form/`));
}