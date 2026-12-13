import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { t } from "../i18n";
import studies from "../test/fixtures/studies.json";
import unassigned from "../test/fixtures/unassigned-reports.json";
import { radiologist, renderScreen, researcher } from "../test/render";
import { capturePosts, http, HttpResponse, server, type JsonBodyType } from "../test/server";
import StudiesPage from "../pages/StudiesPage";

function backend(list: JsonBodyType, status = 200) {
  server.use(
    http.get("/api/studies", () => HttpResponse.json(list, { status })),
    http.get("/api/reports/unassigned/", () => HttpResponse.json(unassigned)),
  );
}

describe("StudiesPage", () => {
  it("lists the studies with a row for each", async () => {
    backend(studies);
    renderScreen(<StudiesPage />, { route: "/badania?dzis=0", user: radiologist });
    const table = await screen.findByRole("table");
    for (const study of studies) expect(within(table).getByText(study.patient_id)).toBeInTheDocument();
  });

  it("shows all studies of a patient, also outside the current filter", async () => {
    const waiting = studies.find((s) => s.segmentation_status === "COMPLETED")!;
    const verified = { ...waiting, orthanc_id: "earlier", segmentation_status: "APPROVED", extraction_status: "APPROVED" };
    backend([...studies, verified]);
    renderScreen(<StudiesPage />, { route: "/badania?filtr=to_review", user: radiologist });
    await userEvent.click(await screen.findByRole("button", { name: waiting.patient_id }));
    expect(screen.getAllByRole("button", { name: waiting.patient_id })).toHaveLength(2);
    expect(within(screen.getByRole("table")).getAllByRole("row")).toHaveLength(3);
    expect(screen.getByRole("searchbox", { name: t("studies.search") })).toHaveValue(waiting.patient_id);
  });

  it("lets the radiologist add studies", async () => {
    backend(studies);
    renderScreen(<StudiesPage />, { route: "/badania?dzis=0", user: radiologist });
    expect(await screen.findByText(t("studies.add"))).toBeInTheDocument();
  });

  it("doesn't let the researcher add studies", async () => {
    backend(studies);
    renderScreen(<StudiesPage />, { route: "/badania?dzis=0", user: researcher });
    await screen.findByRole("table");
    expect(screen.queryByText(t("studies.add"))).not.toBeInTheDocument();
  });

  it.each([
    { user: radiologist, label: t("studies.action.overview"), href: "/badania/verified" },
    { user: researcher, label: t("studies.action.details"), href: "/badania?dzis=0&badanie=verified" },
  ])("opens a verified study for the $user.role at $href", async ({ user, label, href }) => {
    backend([{ ...studies[0], orthanc_id: "verified", segmentation_status: "APPROVED", extraction_status: "APPROVED" }]);
    renderScreen(<StudiesPage />, { route: "/badania?dzis=0", user });
    expect(await screen.findByRole("link", { name: label })).toHaveAttribute("href", href);
  });

  it("says when there are no studies yet", async () => {
    backend([]);
    renderScreen(<StudiesPage />, { route: "/badania", user: radiologist });
    expect(await screen.findByText(t("studies.empty.title"))).toBeInTheDocument();
  });

  it("names an Orthanc outage", async () => {
    backend({ code: "orthanc_unavailable", detail: "Orthanc is down" }, 503);
    renderScreen(<StudiesPage />, { route: "/badania", user: radiologist });
    expect(await screen.findByText(t("studies.error.orthancUnavailable"))).toBeInTheDocument();
    expect(screen.getByRole("button", { name: t("state.retry") })).toBeInTheDocument();
  });

  it("says how far reading each report without a study got", async () => {
    server.use(
      http.get("/api/studies", () => HttpResponse.json(studies)),
      http.get("/api/reports/unassigned/", () => HttpResponse.json([unassigned[0], { ...unassigned[1], status: "FAILED", error: "OCR: no text found" }])),
    );
    renderScreen(<StudiesPage />, { route: "/badania?dzis=0", user: radiologist });
    expect(await screen.findByText(new RegExp(t("studies.card.reading")))).toBeInTheDocument();
    expect(screen.getByText(t("studies.card.failed"))).toBeInTheDocument();
  });

  it("puts a mask of unknown uncertainty first among the studies to review", async () => {
    const unknown = studies.findIndex((s) => s.segmentation_status === "COMPLETED");
    backend(studies.map((s, i) => (i === unknown ? { ...s, uncertainty: null } : s)));
    renderScreen(<StudiesPage />, { route: "/badania?dzis=0&filtr=to_review", user: radiologist });
    const rows = within(await screen.findByRole("table")).getAllByRole("row");
    expect(rows[1]).toHaveTextContent(studies[unknown].patient_id);
  });

  it("deletes a report without a study once confirmed", async () => {
    backend(studies);
    const deleted: string[] = [];
    server.use(
      http.delete("/api/reports/:id/", ({ params }) => {
        deleted.push(String(params.id));
        return new HttpResponse(null, { status: 204 });
      }),
    );
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const user = userEvent.setup();
    renderScreen(<StudiesPage />, { route: "/badania?dzis=0", user: radiologist });
    await user.click(await screen.findByText(unassigned[1].fileName));
    await user.click(screen.getByRole("button", { name: t("studies.unassigned.delete") }));
    expect(await screen.findByText(t("studies.unassigned.delete.done", { name: unassigned[1].fileName }))).toBeInTheDocument();
    expect(deleted).toEqual([unassigned[1].id]);
  });

  it("lets the researcher read a report again, but not pair or delete it", async () => {
    server.use(
      http.get("/api/studies", () => HttpResponse.json(studies)),
      http.get("/api/reports/unassigned/", () => HttpResponse.json([{ ...unassigned[1], status: "COMPLETED" }])),
    );
    const sent = capturePosts("/api/reports/:id/process/");
    const user = userEvent.setup();
    renderScreen(<StudiesPage />, { route: "/badania?dzis=0", user: researcher });
    await user.click(await screen.findByText(unassigned[1].fileName));
    expect(screen.queryByText(t("studies.assign.to"))).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: t("studies.unassigned.delete") })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: t("studies.unassigned.processAgain") }));
    expect(await screen.findByText(t("studies.unassigned.process.done"))).toBeInTheDocument();
    expect(sent.map((s) => s.path)).toEqual([`/api/reports/${unassigned[1].id}/process/`]);
  });

  it("lets the researcher take a study out of training, with a reason", async () => {
    const study = studies[0];
    let excluded = false;
    server.use(
      http.get("/api/studies", () => HttpResponse.json(studies.map((s) => ({ ...s, training_excluded: excluded && s === study })))),
      http.get("/api/reports/unassigned/", () => HttpResponse.json([])),
    );
    const sent: unknown[] = [];
    server.use(
      http.post("/api/models/training/studies/:id/exclude/", async ({ params, request }) => {
        sent.push([params.id, await request.json()]);
        excluded = true;
        return HttpResponse.json({});
      }),
    );
    const user = userEvent.setup();
    renderScreen(<StudiesPage />, { route: `/badania?badanie=${study.orthanc_id}`, user: researcher });
    await user.click(await screen.findByRole("button", { name: t("studies.action.exclude") }));
    // nothing goes out without a reason
    expect(screen.getByRole("button", { name: t("studies.action.exclude") })).toBeDisabled();
    await user.type(screen.getByLabelText(t("studies.exclude.reason")), " artefakty ruchowe ");
    await user.click(screen.getByRole("button", { name: t("studies.action.exclude") }));

    expect(await screen.findByText(t("studies.exclude.already"))).toBeInTheDocument();
    expect(sent).toEqual([[study.orthanc_id, { reason: "artefakty ruchowe" }]]);
    expect(screen.queryByRole("button", { name: t("studies.action.exclude") })).not.toBeInTheDocument();
  });

  it("says why a study could not be excluded and keeps the reason", async () => {
    backend(studies);
    server.use(http.post("/api/models/training/studies/:id/exclude/", () => HttpResponse.json({ code: "already_excluded", detail: "Badanie jest już wyłączone z treningu." }, { status: 409 })));
    const user = userEvent.setup();
    renderScreen(<StudiesPage />, { route: `/badania?badanie=${studies[0].orthanc_id}`, user: researcher });
    await user.click(await screen.findByRole("button", { name: t("studies.action.exclude") }));
    await user.type(screen.getByLabelText(t("studies.exclude.reason")), "zła faza{Enter}");
    expect(await screen.findByText(t("studies.exclude.failed", { why: "Badanie jest już wyłączone z treningu." }))).toBeInTheDocument();
    expect(screen.getByLabelText(t("studies.exclude.reason"))).toHaveValue("zła faza");
  });

  it("doesn't offer it to the radiologist", async () => {
    backend(studies);
    renderScreen(<StudiesPage />, { route: `/badania?badanie=${studies[0].orthanc_id}`, user: radiologist });
    expect(await screen.findByRole("button", { name: t("studies.action.delete") })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: t("studies.action.exclude") })).not.toBeInTheDocument();
  });

  it("says why the backend kept a report it is still reading", async () => {
    backend(studies);
    server.use(http.delete("/api/reports/:id/", () => HttpResponse.json({ code: "processing", detail: "Opis jest w trakcie przetwarzania; spróbuj później." }, { status: 409 })));
    vi.spyOn(window, "confirm").mockReturnValue(true);
    const user = userEvent.setup();
    renderScreen(<StudiesPage />, { route: "/badania?dzis=0", user: radiologist });
    await user.click(await screen.findByText(unassigned[0].fileName));
    await user.click(screen.getByRole("button", { name: t("studies.unassigned.delete") }));
    expect(await screen.findByText("Opis jest w trakcie przetwarzania; spróbuj później.")).toBeInTheDocument();
  });

  it("orders reading a report nobody has processed yet", async () => {
    const uploaded = { ...unassigned[1], status: "UPLOADED" };
    server.use(
      http.get("/api/studies", () => HttpResponse.json(studies)),
      http.get("/api/reports/unassigned/", () => HttpResponse.json([uploaded])),
    );
    const sent = capturePosts("/api/reports/:id/process/");
    const user = userEvent.setup();
    renderScreen(<StudiesPage />, { route: "/badania?dzis=0", user: radiologist });
    await user.click(await screen.findByText(uploaded.fileName));
    await user.click(screen.getByRole("button", { name: t("studies.unassigned.process") }));
    expect(await screen.findByText(t("studies.unassigned.process.done"))).toBeInTheDocument();
    expect(sent.map((s) => s.path)).toEqual([`/api/reports/${uploaded.id}/process/`]);
  });

  it("offers the radiologist another reading only after a failed one", async () => {
    server.use(
      http.get("/api/studies", () => HttpResponse.json(studies)),
      http.get("/api/reports/unassigned/", () => HttpResponse.json([unassigned[1], { ...unassigned[0], status: "FAILED", error: "OCR: no text found" }])),
    );
    const user = userEvent.setup();
    renderScreen(<StudiesPage />, { route: "/badania?dzis=0", user: radiologist });
    await user.click(await screen.findByText(unassigned[1].fileName));
    expect(screen.queryByRole("button", { name: t("studies.unassigned.processAgain") })).not.toBeInTheDocument();
    await user.click(screen.getByText(unassigned[0].fileName));
    expect(screen.getByRole("button", { name: t("studies.unassigned.processAgain") })).toBeInTheDocument();
  });
});
