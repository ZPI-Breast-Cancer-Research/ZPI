import { api, ApiError, API_URL, request } from "../api";
import { toIsoDate } from "../format";
import { t } from "../i18n";
import { MOCK_API, mockDelay } from "../mock";
import { reviewProgress } from "../review/api";
import { isCaseReport, type CaseReport } from "../review/extraction";

export type ImageStatus =
  | "queued"
  | "processing"
  | "error"
  | "to_review"
  | "saving"
  | "verified_unchanged"
  | "verified_corrected";

export type ReportStatus = "missing" | "extracting" | "error" | "ready" | "to_review" | "verified_unchanged" | "verified_corrected";

export interface Study {
  orthanc_id: string;
  // the study's number in MARIA, e.g. "0012"
  number?: string | null;
  study_instance_uid: string | null;
  patient_id: string | null;
  study_date: string | null;
  description: string | null;
  modalities: string[];
  series_count: number;
  extraction_status: string;
  segmentation_status: string;
  uncertainty: number | null;
  // mask and active report verified: no new report, no new run
  closed?: boolean;
  // taken out of training for good
  training_excluded?: boolean;
}

export interface StudyRow {
  id: string;
  number: string | null;
  patientId: string;
  studyDate: string | null;
  image: ImageStatus | null;
  report: ReportStatus | null;
  uncertainty: number | null;
  // ISO date and time the image was verified
  verifiedAt: string | null;
  // mask and active report verified: the backend refuses a new report, a new run and deleting
  closed: boolean;
  // taken out of training for good, its masks never train a model
  trainingExcluded: boolean;
}

export interface UnassignedReport {
  id: string;
  fileName: string;
  kind: "text" | "scan";
  addedAt: string;
  // the uploaded file, there before anyone reads it
  originalUrl: string | null;
  // null until the extraction worker has read it
  report: CaseReport | null;
  reading: ReadingState | null;
  // why reading failed, never the report's text
  error: string | null;
}

export type ReadingState = "uploaded" | "reading" | "read" | "failed";

export type StepState = "done" | "running" | "waiting" | "waiting_report" | "error";

export interface ProcessingStep {
  key: "pacs" | "convert" | "segmentation" | "extraction";
  state: StepState;
}

function dicomDateToIso(value: string | null): string | null {
  return value && /^\d{8}$/.test(value) ? `${value.slice(0, 4)}-${value.slice(4, 6)}-${value.slice(6, 8)}` : null;
}

const todayAt = (time: string) => `${toIsoDate(new Date())}T${time}`;

function mockRows(): StudyRow[] {
  const verifiedAt: Record<string, string> = { s6: todayAt("09:12"), s7: todayAt("08:47"), s8: todayAt("10:40") };
  const rows = (
    [
      ["processing", "missing", null],
      ["queued", "extracting", null],
      ["error", "ready", null],
      ["to_review", "to_review", 0.58],
      ["to_review", "missing", 0.51],
      ["verified_unchanged", "to_review", 0.44],
      ["verified_corrected", "verified_corrected", 0.4],
      ["saving", "missing", 0.37],
    ] as [ImageStatus, ReportStatus, number | null][]
  ).map(([image, report, uncertainty], i) => ({
    id: `s${i + 1}`,
    number: String(i + 1).padStart(4, "0"),
    patientId: `P-${String(101 + i * 7).padStart(4, "0")}`,
    studyDate: `2026-10-${String(26 - i).padStart(2, "0")}`,
    image,
    report,
    uncertainty,
    verifiedAt: verifiedAt[`s${i + 1}`] ?? null,
    closed: false,
    trainingExcluded: false,
  }));
  // P-0143 has been here before
  const earlier = ["2025-09-18", "2025-03-12", "2024-01-15"].map((studyDate, i) => ({
    ...rows[6],
    id: `s${i + 9}`,
    number: String(i + 9).padStart(4, "0"),
    studyDate,
    verifiedAt: null,
  }));
  return [...rows, ...earlier];
}

const mockExcluded = new Set<string>();

// mock rows follow what was approved on the review screen in this session
function withReview(row: StudyRow): StudyRow {
  const { mask, form, done } = reviewProgress(row.id);
  if (!mask && !form) return row;
  return {
    ...row,
    image: mask === "corrected" ? "verified_corrected" : mask ? "verified_unchanged" : row.image,
    report: form ? "verified_unchanged" : row.report,
    verifiedAt: done ? toIsoDate(new Date()) + "T" + new Date().toTimeString().slice(0, 5) : row.verifiedAt,
  };
}

// the backend uses its own status words (PENDING, COMPLETED…); the list speaks in the stages of the review
const IMAGE_FROM_BACKEND: Record<string, ImageStatus> = {
  PENDING: "queued",
  PROCESSING: "processing",
  COMPLETED: "to_review",
  APPROVED: "verified_unchanged",
  CORRECTED: "verified_corrected",
  REJECTED: "error",
  FAILED: "error",
  queued: "queued",
};

const READING_FROM_BACKEND: Record<string, ReadingState> = {
  UPLOADED: "uploaded",
  PENDING: "reading",
  PROCESSING: "reading",
  COMPLETED: "read",
  REJECTED: "read",
  FAILED: "failed",
};

const REPORT_FROM_BACKEND: Record<string, ReportStatus> = {
  PENDING: "extracting",
  PROCESSING: "extracting",
  COMPLETED: "to_review",
  APPROVED: "verified_unchanged",
  CORRECTED: "verified_corrected",
  REJECTED: "to_review",
  FAILED: "error",
  missing: "missing",
};

export async function listStudies(): Promise<StudyRow[]> {
  if (MOCK_API) return mockDelay(mockRows().map(withReview).map((row) => ({ ...row, trainingExcluded: mockExcluded.has(row.id) })));
  const url = API_URL || window.location.origin;
  const { data } = await request(api.get<Study[]>("/api/studies"), url);
  // plain `npm run dev` has no gateway, so /api returns index.html instead of JSON
  if (!Array.isArray(data)) throw new ApiError(t("api.badResponse", { url }), "backend_unreachable");
  return data.map((study) => ({
    id: study.orthanc_id,
    number: study.number ?? null,
    patientId: study.patient_id ?? "—",
    studyDate: dicomDateToIso(study.study_date),
    image: IMAGE_FROM_BACKEND[study.segmentation_status] ?? null,
    report: REPORT_FROM_BACKEND[study.extraction_status] ?? null,
    uncertainty: study.uncertainty,
    verifiedAt: null,
    closed: study.closed ?? false,
    trainingExcluded: study.training_excluded ?? false,
  }));
}

export async function listUnassignedReports(): Promise<UnassignedReport[]> {
  if (MOCK_API) {
    return mockDelay([
      { id: "r7", fileName: "opis_7.txt", kind: "text", addedAt: "2026-10-24", originalUrl: null, report: null, reading: "reading", error: null },
      { id: "r2", fileName: "skan_2.jpg", kind: "scan", addedAt: "2026-10-22", originalUrl: null, report: null, reading: "failed", error: "OCR: no text found" },
    ]);
  }
  const { data } = await request(
    api.get<
      { id: string; fileName: string; kind: UnassignedReport["kind"]; addedAt: string | null; status?: string; error?: string; originalUrl?: string | null; report?: unknown }[]
    >("/api/reports/unassigned/"),
  );
  return data.map((report) => ({
    id: report.id,
    fileName: report.fileName,
    kind: report.kind,
    addedAt: report.addedAt ?? "",
    originalUrl: report.originalUrl ?? null,
    report: isCaseReport(report.report) ? report.report : null,
    reading: READING_FROM_BACKEND[report.status ?? ""] ?? null,
    error: report.error || null,
  }));
}

// orders OCR and extraction of a report, the first time or again; the backend checks who may
export async function processReport(reportId: string): Promise<void> {
  if (MOCK_API) return mockDelay(undefined, 300);
  await request(api.post(`/api/reports/${reportId}/process/`));
}

// TODO: no backend endpoint for the processing steps yet
export async function getProcessingSteps(study: StudyRow): Promise<ProcessingStep[]> {
  const done = study.image !== "queued" && study.image !== "processing" && study.image !== "error";
  return mockDelay([
    { key: "pacs", state: "done" },
    { key: "convert", state: study.image === "queued" ? "waiting" : study.image === "error" ? "error" : "done" },
    { key: "segmentation", state: done ? "done" : study.image === "processing" ? "running" : "waiting" },
    {
      key: "extraction",
      state:
        study.report === "missing"
          ? "waiting_report"
          : study.report === "extracting"
            ? "running"
            : study.report === "error"
              ? "error"
              : "done",
    },
  ]);
}

export interface UploadProgress {
  loaded: number; // bytes sent so far
  total: number; // bytes of the whole request
}

export async function sendStudy(
  archiveFile?: File,
  reportFile?: File,
  onProgress?: (progress: UploadProgress) => void,
): Promise<unknown> {
  if (MOCK_API) return mockDelay(null, 400);
  const formData = new FormData();
  if (archiveFile) formData.append("archives", archiveFile);
  if (reportFile) formData.append("report", reportFile);

  // no client timeout: sending a whole study (hundreds of MB) and pushing it to Orthanc takes
  // longer than the default 15 s, and an aborted request would be shown as "no connection"
  const { data } = await request(
    api.post("/api/studies/import/", formData, {
      timeout: 0,
      onUploadProgress: (event) => {
        const total = event.total ?? (archiveFile?.size ?? 0) + (reportFile?.size ?? 0);
        onProgress?.({ loaded: event.loaded, total: Math.max(total, event.loaded) });
      },
    }),
  );
  return data;
}

// removes the study (Orthanc, masks, database); its reports stay, without a study. The backend
// refuses a verified study and one that is still being processed
export async function deleteStudy(studyId: string): Promise<void> {
  if (MOCK_API) return mockDelay(undefined, 300);
  await request(api.delete(`/api/studies/${studyId}/`));
}

// takes the study out of training for good; the reason goes to the event log
export async function excludeStudy(studyId: string, reason: string): Promise<void> {
  if (MOCK_API) {
    mockExcluded.add(studyId);
    return mockDelay(undefined, 300);
  }
  await request(api.post(`/api/models/training/studies/${studyId}/exclude/`, { reason }));
}

// removes a report without a study, file included; refused while it is being processed
export async function deleteReport(reportId: string): Promise<void> {
  if (MOCK_API) return mockDelay(undefined, 300);
  await request(api.delete(`/api/reports/${reportId}/`));
}

export async function attachReport(studyId: string, source: File | string): Promise<void> {
  if (MOCK_API) return mockDelay(undefined, 400);
  const formData = new FormData();
  if (source instanceof File) {
    formData.append("report", source);
    await request(api.post(`/api/studies/${studyId}/attach-report/`, formData));
  } else {
    await request(api.post(`/api/studies/${studyId}/attach-existing-report/`, { report_id: source }));
  }
}
