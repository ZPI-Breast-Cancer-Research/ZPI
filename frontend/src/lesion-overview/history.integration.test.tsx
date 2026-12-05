import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import type { User } from "../auth/api";
import { t } from "../i18n";
import LesionOverviewPage from "../pages/LesionOverviewPage";
import { caseReport } from "../test/extraction";
import overview from "../test/fixtures/review-overview.json";
import studies from "../test/fixtures/studies.json";
import { radiologist, renderScreen, researcher } from "../test/render";
import { http, HttpResponse, server, type JsonBodyType } from "../test/server";

vi.mock("../viewer/Viewer", () => import("../test/viewer"));

const study = (orthanc_id: string, study_date: string, changes = {}) => ({
  ...studies[0],
  orthanc_id,
  study_date,
  patient_id: "P-1",
  segmentation_status: "APPROVED",
  extraction_status: "APPROVED",
  ...changes,
});

const measured = (sizeMm: number, totalMl = 1) => ({ source: "approved", largest: { sizeMm, volumeMl: totalMl }, totalMl });

function report(birads: "3" | "4a") {
  const source = caseReport();
  const accepted = structuredClone(source.result.data!);
  accepted.wniosek.birads = birads;
  return { source, accepted };
}

const overviews: Record<string, Record<string, JsonBodyType>> = {
  now: { studyDate: "2026-10-20", studyNumber: "0007", measurements: measured(18, 3), report: report("4a") },
  before: { studyDate: "2025-09-18", studyNumber: "0004", measurements: measured(14, 1.5), report: report("3") },
};

function renderHistory(list: JsonBodyType[], user: User = radiologist) {
  server.use(
    http.get("/api/studies", () => HttpResponse.json(list)),
    http.get("/api/review/cases/:id/review-overview/", ({ params }) => {
      const id = String(params.id);
      return HttpResponse.json({ ...overview, patientId: "P-1", studyId: id, ...overviews[id] });
    }),
  );
  renderScreen(
    <Routes>
      <Route path="badania/:studyId" element={<LesionOverviewPage />} />
    </Routes>,
    { route: "/badania/now", user },
  );
}

const NOW = study("now", "20261020");
const BEFORE = study("before", "20250918");

describe("StudyHistory", () => {
  beforeEach(() => sessionStorage.clear());

  it("lists the patient's studies, newest first, with BI-RADS and size", async () => {
    renderHistory([BEFORE, study("someone-else", "20260101", { patient_id: "P-2" }), NOW]);
    const before = await screen.findByRole("link", { name: /18\.09\.2025.*14 mm/ });
    expect(before).toHaveTextContent(`${t("field.birads")} 3`);
    const rows = within(before.closest("ul")!).getAllByRole("link");
    expect(rows.map((row) => row.getAttribute("href"))).toEqual(["/badania/now", "/badania/before"]);
    expect(rows[0]).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("img", { name: "18.09.2025: 14 mm, 20.10.2026: 18 mm" })).toBeInTheDocument();
  });

  it("follows the volume as well as the size, with the change since the first study", async () => {
    renderHistory([NOW, BEFORE]);
    expect(await screen.findByRole("img", { name: "18.09.2025: 14 mm, 20.10.2026: 18 mm" })).toBeInTheDocument();
    expect(screen.getByText(t("history.change", { change: "+29%", unit: "mm" }))).toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: "cm³" }));
    expect(screen.getByRole("img", { name: "18.09.2025: 1,50 cm³, 20.10.2026: 3,00 cm³" })).toBeInTheDocument();
    expect(screen.getByText(t("history.change", { change: "+100%", unit: "cm³" }))).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "cm³" })).toHaveAttribute("aria-pressed", "true");
  });

  it("opens another study in its place", async () => {
    renderHistory([NOW, BEFORE]);
    await userEvent.click(await screen.findByRole("link", { name: /18\.09\.2025/ }));
    expect(await screen.findByText("#0004")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /18\.09\.2025/ })).toHaveAttribute("aria-current", "page");
  });

  it("stays with a single study, without the chart", async () => {
    renderHistory([NOW]);
    expect(await screen.findByRole("heading", { name: t("history.title") })).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: /20\.10\.2026/ })).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: /18 mm/ })).not.toBeInTheDocument();
  });

  it("folds away and comes back", async () => {
    const user = userEvent.setup();
    renderHistory([NOW, BEFORE]);
    await screen.findByRole("link", { name: /18\.09\.2025/ });
    await user.click(screen.getByRole("button", { name: t("history.hide") }));
    expect(screen.queryByRole("link", { name: /18\.09\.2025/ })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: `${t("history.title")} 2` }));
    expect(screen.getByRole("link", { name: /18\.09\.2025/ })).toBeInTheDocument();
  });

  it("takes a radiologist to the review of a study that still waits", async () => {
    renderHistory([NOW, study("waiting", "20261101", { segmentation_status: "COMPLETED" })]);
    expect(await screen.findByRole("link", { name: /01\.11\.2026/ })).toHaveAttribute("href", "/weryfikacja/waiting");
  });

  it("only names a waiting study for a researcher", async () => {
    renderHistory([NOW, study("waiting", "20261101", { segmentation_status: "COMPLETED" })], researcher);
    expect(await screen.findByText("01.11.2026")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /01\.11\.2026/ })).not.toBeInTheDocument();
  });

  it("says when the other studies could not be loaded", async () => {
    renderHistory([]);
    server.use(http.get("/api/studies", () => HttpResponse.json({ detail: "PACS" }, { status: 400 })));
    expect(await screen.findByText(t("history.error"))).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /20\.10\.2026/ })).toBeInTheDocument();
  });
});
