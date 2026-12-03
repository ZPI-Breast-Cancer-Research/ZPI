import { api, request } from "../api";
import { mockDelay, mockScenario, mockStudyUid, MOCK_API } from "../mock";
import type { SegRef } from "../viewer/types";
import { isCaseReport, type CaseReport, type Extraction } from "../review/extraction";
import { listStudies } from "../studies/api";

export interface OverviewReport {
  source: CaseReport;
  accepted: Extraction;
}

export interface Measurements {
  // the model's mask stands in while a corrected one is still being saved
  source: "approved" | "model";
  // the biggest connected part of the mask; size is its longest diameter in mm
  largest: { sizeMm: number; volumeMl: number };
  // every part together
  totalMl: number;
}

function isMeasurements(value: unknown): value is Measurements {
  const m = value as Measurements | null;
  return !!m && typeof m === "object" && !!m.largest && typeof m.largest.sizeMm === "number" && typeof m.totalMl === "number";
}

export interface Overview {
  studyId: string;
  studyNumber: string;
  patientId: string;
  age: number | null;
  studyDate: string;
  description: string;
  status: "verified" | "saving";
  studyUid: string | null;
  // approved mask and the model's original one
  masks: { approved: SegRef | null; model: SegRef | null };
  mask: { corrected: boolean; version: number; date: string; by: string };
  measurements: Measurements | null;
  report: OverviewReport | null;
  reportPending?: boolean;
  comparison: { feature: "largestSize" | "quadrant"; fromMask: string | number | null; fromReport: string | number | null; match: boolean | null }[];
  verification: {
    by: string;
    date: string;
    // the model's mask against the approved one
    agreement: { dice: number | null; iou: number | null; volumeMl: number | null } | null;
    segmentationVersion: string;
    extractionVersion: string | null;
  };
}

// mm and ml of P-0143's earlier studies in the mock; the first one had no lesion
const MOCK_EARLIER: Record<string, [number, number] | null> = { s9: [14, 1.62], s10: [9, 0.78], s11: null };

// ?mock=saving / ?mock=no-report preview the other states
export async function fetchOverview(studyId: string): Promise<Overview> {
  if (MOCK_API) {
    const scenario = mockScenario();
    const saving = scenario === "saving";
    const noReport = scenario === "no-report";
    const studyUid = await mockStudyUid(0);
    const row = (await listStudies()).find((study) => study.id === studyId);
    const size = studyId in MOCK_EARLIER ? MOCK_EARLIER[studyId] : ([18, 2.41] as const);
    return mockDelay({
      studyId,
      studyNumber: row?.number ?? "0007",
      patientId: row?.patientId ?? "P-0143",
      age: null,
      studyDate: row?.studyDate ?? "2026-10-20",
      description: "MR piersi z kontrastem",
      status: saving ? "saving" : "verified",
      studyUid,
      // mock studies are not in Orthanc, so there is no SEG to point to
      masks: { approved: null, model: null },
      mask: { corrected: true, version: 1, date: "2026-10-21", by: "Użytkownik" },
      measurements: saving || !size ? null : { source: "approved", largest: { sizeMm: size[0], volumeMl: size[1] }, totalMl: size[1] },
      report: null,
      comparison: [
        { feature: "largestSize", fromMask: null, fromReport: "16 mm", match: null },
        { feature: "quadrant", fromMask: null, fromReport: "KGZ", match: null },
      ],
      verification: {
        by: "Użytkownik",
        date: "2026-10-21",
        agreement: { dice: 0.87, iou: 0.77, volumeMl: 1.2 },
        segmentationVersion: "7",
        extractionVersion: noReport ? null : "3",
      },
    });
  }
  const { data } = await request(api.get<Overview>(`/api/review/cases/${encodeURIComponent(studyId)}/review-overview/`));
  const ready = !!data.report && isCaseReport(data.report.source);
  return {
    ...data,
    measurements: isMeasurements(data.measurements) ? data.measurements : null,
    report: ready ? data.report : null,
    reportPending: !ready && !!data.report,
    verification: { ...data.verification, agreement: data.verification.agreement ?? null },
  };
}
