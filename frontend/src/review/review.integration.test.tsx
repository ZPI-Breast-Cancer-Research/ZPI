import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { api } from "../api";
import { t } from "../i18n";
import { deleteDraft, loadDraft, saveDraft } from "./draft";
import type { Extraction } from "./extraction";
import { blankForm, withLesion } from "./manual";
import { caseReport, extraction, lesion, observation } from "../test/extraction";
import reviewCase from "../test/fixtures/review-case.json";
import queue from "../test/fixtures/review-queue.json";
import { radiologist, renderScreen } from "../test/render";
import { capturePosts, http, HttpResponse, server, type JsonBodyType } from "../test/server";
import { viewerControls } from "../test/viewer";
import ReviewPage from "../pages/ReviewPage";

vi.mock("../viewer/Viewer", () => import("../test/viewer"));

// drafts live in IndexedDB, which jsdom doesn't have
vi.mock("./draft", () => ({
  loadDraft: vi.fn(async () => null),
  saveDraft: vi.fn(async () => "2026-11-14T10:00"),
  deleteDraft: vi.fn(async () => undefined),
}));

const studyId = queue[0].studyId;
const base = `/api/review/cases/${studyId}`;

// one mass on mammography, with a conclusion: what most reports in the queue look like
const report = (): Extraction =>
  extraction({
    zmiany: [
      lesion({
        strona: "prawa",
        birads: "4a",
        obserwacje: [
          observation({
            typ: "zmiana ogniskowa",
            lokalizacje: ["kwadrant górny zewnętrzny"],
            wymiary: { wartosci: [12], jednostka: "mm", kwalifikator: "dokładny" },
            ksztalt: "nieregularny",
            brzeg: "spikularny",
            cytat: "zmiana ogniskowa 12 mm",
          }),
        ],
      }),
    ],
    wniosek: { birads: "4a", tekst: "BI-RADS 4a", zalecenie: "biopsja" },
  });

function backend(overrides: Record<string, JsonBodyType> = {}) {
  server.use(
    http.get("/api/review/queue/", () => HttpResponse.json(queue)),
    http.get(`${base}/`, () => HttpResponse.json({ ...reviewCase, studyId, report: caseReport(report()), ...overrides })),
  );
  return capturePosts(`${base}/approve-form/`, `${base}/approve-mask/`, `${base}/approve/`, `${base}/unapprove-form/`, `${base}/reopen/`);
}

function renderReview(route = `/weryfikacja/${studyId}`) {
  renderScreen(
    <Routes>
      <Route path="weryfikacja/:studyId?" element={<ReviewPage />} />
      <Route path="badania" element={<h1>badania</h1>} />
    </Routes>,
    { route, user: radiologist },
  );
}

const button = (name: string) => screen.findByRole("button", { name });
const paths = (sent: { path: string }[]) => sent.map((s) => s.path.replace(`${base}/`, "").replace(/\/$/, ""));
const confirmEverything = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(await button(t("study.confirm")));
  await user.click(await button(t("review.confirmLesion", { n: 1 })));
  await user.click(await button(t("conclusion.confirm")));
};

beforeEach(() => {
  vi.mocked(loadDraft).mockResolvedValue(null);
  vi.mocked(saveDraft).mockClear();
  vi.mocked(deleteDraft).mockClear();
});

describe("ReviewPage", () => {
  it("opens the first case of the queue", async () => {
    backend();
    renderReview("/weryfikacja");
    expect(await screen.findByText(`#${reviewCase.studyNumber}`)).toBeInTheDocument();
  });

  it("goes back to the studies when the queue is empty", async () => {
    server.use(http.get("/api/review/queue/", () => HttpResponse.json([])));
    renderReview("/weryfikacja");
    expect(await screen.findByRole("heading", { name: "badania" })).toBeInTheDocument();
  });

  it("shows the error when the case can't be loaded", async () => {
    server.use(
      http.get("/api/review/queue/", () => HttpResponse.json(queue)),
      http.get(`${base}/`, () => HttpResponse.json({ detail: "Nie znaleziono." }, { status: 404 })),
    );
    renderReview();
    expect(await screen.findByText(t("review.error"))).toBeInTheDocument();
    expect(screen.getByText("Nie znaleziono.")).toBeInTheDocument();
  });

  it("turns the tools off while the mask is shown in 3D", async () => {
    const user = userEvent.setup();
    backend();
    renderReview();
    await user.click(await button(t("viewer.3d")));
    expect(await button(t("viewer.brush"))).toHaveAttribute("aria-disabled", "true");
    await user.click(await button(t("viewer.slices")));
    expect(await button(t("viewer.brush"))).not.toHaveAttribute("aria-disabled");
  });

  it("waits while the worker hasn't read the report", async () => {
    backend({ report: "pending" });
    renderReview();
    expect(await screen.findByText(t("review.original.pending"))).toBeInTheDocument();
    expect(screen.getByText(t("review.formWaitsRead"))).toBeInTheDocument();
  });

  it("offers to attach a report when there is none", async () => {
    backend({ report: null });
    renderReview();
    expect(await screen.findByText(t("review.noReport"))).toBeInTheDocument();
    expect(screen.getByRole("link", { name: t("review.attachReport") })).toHaveAttribute("href", `/badania?badanie=${studyId}`);
  });
});

describe("verifying a case", () => {
  it("sends the form once every field is confirmed, each field as confirmed", async () => {
    const sent = backend();
    const user = userEvent.setup();
    renderReview();
    await confirmEverything(user);

    await waitFor(() => expect(paths(sent)).toEqual(["approve-form"]));
    const { report: approved, fields } = sent[0].body as { report: Extraction; fields: Record<string, string> };
    expect(approved).toEqual(report());
    expect(new Set(Object.values(fields))).toEqual(new Set(["confirmed"]));
    expect(fields["zmiany.0.obserwacje.0.brzeg"]).toBe("confirmed");
  });

  it("verifies the case when the mask is approved after the form", async () => {
    const sent = backend();
    const user = userEvent.setup();
    renderReview();
    await confirmEverything(user);
    await user.click(await button(t("review.mask.approve")));

    await waitFor(() => expect(paths(sent)).toEqual(["approve-form", "approve-mask", "approve"]));
    expect(sent[1].body).toEqual({ mask: "confirmed", edits: 0 });
    expect(sent[2].body).toMatchObject({ mask: "confirmed", edits: 0, report: report() });
  });

  it("approves a corrected mask with the mask itself as a DICOM SEG", async () => {
    const sent = backend();
    const post = vi.spyOn(api, "post");
    const user = userEvent.setup();
    renderReview();
    await user.click(await button("brush stroke"));
    await user.click(await button("brush stroke"));
    await user.click(await button(t("review.mask.approve")));

    await waitFor(() => expect(paths(sent)).toEqual(["approve-mask"]));
    const [, form] = post.mock.calls.find(([url]) => String(url).endsWith("/approve-mask/"))!;
    expect((form as FormData).get("seg")).toBeInstanceOf(Blob);
    expect((form as FormData).get("edits")).toBe("2");
    expect(await button(t("review.mask.unapprove"))).toBeInTheDocument();
    post.mockRestore();
  });

  it("sends nothing when the corrected mask cannot be written as a SEG, and says why", async () => {
    const sent = backend();
    viewerControls.exportFails = "empty";
    try {
      const user = userEvent.setup();
      renderReview();
      await user.click(await button("brush stroke"));
      await user.click(await button(t("review.mask.approve")));

      const message = await screen.findByRole("status");
      await waitFor(() => expect(message).toHaveTextContent(t("review.mask.export.empty")));
      expect(within(message).queryByRole("button", { name: t("review.retry") })).not.toBeInTheDocument();
      expect(sent).toEqual([]);
      expect(screen.getByRole("button", { name: t("review.mask.approve") })).toBeInTheDocument();
    } finally {
      viewerControls.exportFails = null;
    }
  });

  it("sends a corrected field as corrected", async () => {
    const sent = backend();
    const user = userEvent.setup();
    renderReview();
    await user.click(await screen.findByText(t("row.recommendation")));
    const field = screen.getByLabelText(t("row.recommendation"));
    await user.clear(field);
    await user.type(field, "kontrola za 6 miesięcy{Enter}");
    await confirmEverything(user);

    await waitFor(() => expect(paths(sent)).toEqual(["approve-form"]));
    const body = sent[0].body as { report: Extraction; fields: Record<string, string> };
    expect(body.report.wniosek.zalecenie).toBe("kontrola za 6 miesięcy");
    expect(body.fields["wniosek.zalecenie"]).toBe("corrected");
    expect(body.fields["wniosek.birads"]).toBe("confirmed");
  });

  it("shows a waiting field as text and opens it on a click", async () => {
    backend();
    const user = userEvent.setup();
    renderReview();
    const value = await screen.findByText("biopsja");
    expect(screen.queryByLabelText(t("row.recommendation"))).not.toBeInTheDocument();

    await user.click(value);
    expect(screen.getByLabelText(t("row.recommendation"))).toHaveFocus();
  });

  it("takes the form back when a confirmed lesion waits again", async () => {
    const sent = backend();
    const user = userEvent.setup();
    renderReview();
    await confirmEverything(user);
    await waitFor(() => expect(paths(sent)).toEqual(["approve-form"]));

    await user.click(screen.getByTitle(t("review.unconfirmLesionTitle")));
    await waitFor(() => expect(paths(sent)).toEqual(["approve-form", "unapprove-form"]));
    expect(await button(t("review.confirmLesion", { n: 1 }))).toBeInTheDocument();
  });
});

describe("folding the form", () => {
  const band = (title: string) => screen.findByRole("button", { name: new RegExp(`^${title}`) });

  it("folds a section and opens it again", async () => {
    backend();
    const user = userEvent.setup();
    renderReview();
    const conclusion = await band(t("row.section.conclusion"));
    expect(screen.getByText(t("row.recommendation"))).toBeInTheDocument();

    await user.click(conclusion);
    expect(conclusion).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByText(t("row.recommendation"))).not.toBeInTheDocument();

    await user.click(conclusion);
    expect(screen.getByText(t("row.recommendation"))).toBeInTheDocument();
  });

  it("opens a folded section when the waiting fields are shown", async () => {
    backend();
    const user = userEvent.setup();
    renderReview();
    const breasts = await band(t("row.section.breasts"));
    await user.click(breasts);
    expect(breasts).toHaveAttribute("aria-expanded", "false");

    const many = new RegExp(t("review.missing.manyFields", { n: 999 }).replace("999", "\\d+"));
    await user.click(screen.getByRole("button", { name: many }));
    await waitFor(() => expect(breasts).toHaveAttribute("aria-expanded", "true"));
  });

  it("keeps a part open once it is confirmed", async () => {
    backend();
    const user = userEvent.setup();
    renderReview();
    await user.click(await button(t("study.confirm")));
    expect(await band(t("row.section.case"))).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: new RegExp(`^${t("row.section.breasts")}`) })).toBeInTheDocument();
  });

  it("shows a report without lesions as a part with nothing to check", async () => {
    backend({ report: caseReport({ ...report(), zmiany: [] }) });
    renderReview();
    expect(await band(t("review.lesions"))).toHaveTextContent(t("review.lesions.none"));
    expect(screen.getByText(t("review.original.noLesions"))).toBeInTheDocument();
  });

  it("folds the lesion with its confirm button", async () => {
    backend();
    const user = userEvent.setup();
    renderReview();
    const strip = await band(t("row.section.lesion", { n: 1 }));
    await user.click(strip);
    expect(strip).toHaveAttribute("aria-expanded", "false");
    expect(screen.queryByRole("button", { name: t("review.confirmLesion", { n: 1 }) })).not.toBeInTheDocument();
  });

  it("opens the next lesion from the arrow", async () => {
    const two = report();
    two.zmiany.push(lesion({ id: 2, strona: "lewa" }));
    backend({ report: caseReport(two) });
    const user = userEvent.setup();
    renderReview();
    await user.click(await band(t("review.lesion.of", { n: 1, total: 2 })));

    await user.click(screen.getByRole("button", { name: t("review.lesion.next") }));
    expect(await band(t("review.lesion.of", { n: 2, total: 2 }))).toHaveAttribute("aria-expanded", "true");
    expect(screen.getByRole("button", { name: t("review.confirmLesion", { n: 2 }) })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: t("review.lesion.next") })).toBeDisabled();
  });
});

describe("drafts", () => {
  it("puts back the answers left last time and says when", async () => {
    vi.mocked(loadDraft).mockResolvedValue({ savedAt: "2026-11-13T18:05", answers: { edits: { "wniosek.zalecenie": "USG za 3 miesiące" }, confirmed: [], added: [] }, mask: null });
    const sent = backend();
    const user = userEvent.setup();
    renderReview();
    expect(await screen.findByText(t("review.draft.restored"), { exact: false })).toBeInTheDocument();
    await confirmEverything(user);

    await waitFor(() => expect(paths(sent)).toEqual(["approve-form"]));
    expect((sent[0].body as { report: Extraction }).report.wniosek.zalecenie).toBe("USG za 3 miesiące");
  });

  it("keeps the doctor's answers as a draft a moment after a change", async () => {
    backend();
    const user = userEvent.setup();
    renderReview();
    await user.click(await button(t("study.confirm")));
    await waitFor(() => expect(saveDraft).toHaveBeenCalled(), { timeout: 2000 });
    const [owner, id, draft] = vi.mocked(saveDraft).mock.lastCall!;
    expect([owner, id]).toEqual([radiologist.login, studyId]);
    expect(draft.answers?.confirmed).toContain("piersi.lewa.budowa");
  });
});

describe("a form filled in by hand", () => {
  const saved = (data: Extraction) => {
    const made = caseReport(data);
    return { ...made, result: { ...made.result, source: "manual" } };
  };
  const recommend = async (user: ReturnType<typeof userEvent.setup>, text: string) => {
    await user.click(await screen.findByText(t("row.recommendation")));
    await user.type(screen.getByLabelText(t("row.recommendation")), `${text}{Enter}`);
  };

  it("starts empty and sends nothing until every field is answered", async () => {
    const sent = backend({ report: null });
    const user = userEvent.setup();
    renderReview();
    await user.click(await button(t("manual.start")));
    expect(screen.getByText(t("manual.title"))).toBeInTheDocument();
    await recommend(user, "biopsja");
    await user.click(await button(t("study.confirm")));
    expect(sent).toEqual([]);

    await user.click(await button(t("conclusion.confirm")));
    await waitFor(() => expect(paths(sent)).toEqual(["approve-form"]));
    const body = sent[0].body as { report: Extraction; fields: Record<string, string> };
    expect(body.report.zmiany).toEqual([]);
    expect(body.report.wniosek.zalecenie).toBe("biopsja");
    expect(screen.getByText(t("rows.entered"))).toBeInTheDocument();
  });

  it("adds lesions by breast and removes one with its answers", async () => {
    const sent = backend({ report: null });
    const ask = vi.spyOn(window, "confirm").mockReturnValue(true);
    const user = userEvent.setup();
    renderReview();
    await user.click(await button(t("manual.start")));
    await user.click(await button(`+ ${t("manual.lesion.addRight")}`));
    await user.click(await button(`+ ${t("manual.lesion.addLeft")}`));
    await user.click(await button(t("manual.lesion.remove", { n: 2 })));
    expect(ask).toHaveBeenCalledWith(t("manual.lesion.removeConfirm", { n: 2 }));
    await confirmEverything(user);

    await waitFor(() => expect(paths(sent)).toEqual(["approve-form"]));
    const { report: sentForm } = sent[0].body as { report: Extraction };
    expect(sentForm.zmiany.map((z) => [z.strona, z.obserwacje.map((o) => o.modalnosc)])).toEqual([["prawa", ["mri"]]]);

    // taken out of a saved form, a lesion sends it again and doesn't take it back
    await user.click(await button(t("manual.lesion.remove", { n: 1 })));
    await waitFor(() => expect(paths(sent)).toEqual(["approve-form", "approve-form"]));
    expect((sent[1].body as { report: Extraction }).report.zmiany).toEqual([]);
    ask.mockRestore();
  });

  it("takes a saved form back when a lesion is added to it", async () => {
    const sent = backend({ report: null });
    const user = userEvent.setup();
    renderReview();
    await user.click(await button(t("manual.start")));
    await user.click(await button(t("study.confirm")));
    await user.click(await button(t("conclusion.confirm")));
    await waitFor(() => expect(paths(sent)).toEqual(["approve-form"]));
    await user.click(await button(`+ ${t("manual.lesion.addLeft")}`));
    await waitFor(() => expect(paths(sent)).toEqual(["approve-form", "unapprove-form"]));
  });

  it("leaves an approved mask alone when the form is started and given up", async () => {
    const sent = backend({ report: null, maskApproved: "confirmed" });
    const ask = vi.spyOn(window, "confirm").mockReturnValue(true);
    const user = userEvent.setup();
    renderReview();
    await user.click(await button(t("manual.start")));
    await user.click(await button(t("manual.cancel")));
    expect(await button(t("manual.start"))).toBeInTheDocument();
    expect(sent).toEqual([]);
    ask.mockRestore();
  });

  it("verifies the case together with the mask approved before", async () => {
    const sent = backend({ report: null, maskApproved: "confirmed" });
    const user = userEvent.setup();
    renderReview();
    await user.click(await button(t("manual.start")));
    await user.click(await button(t("study.confirm")));
    await user.click(await button(t("conclusion.confirm")));
    await waitFor(() => expect(paths(sent).sort()).toEqual(["approve", "approve-form"]));
  });

  it("opens a saved form to change it, lesions included", async () => {
    backend({ report: saved(report()) });
    renderReview();
    expect(await screen.findByText(t("manual.saved"))).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: t("manual.cancel") })).not.toBeInTheDocument();
    expect(await button(t("manual.lesion.remove", { n: 1 }))).toBeInTheDocument();
  });

  it("comes back from the draft", async () => {
    const { form } = withLesion(blankForm(), "lewa");
    vi.mocked(loadDraft).mockResolvedValue({ savedAt: "2026-11-13T18:05", answers: { edits: { "zmiany.0.birads": "4b" }, confirmed: [], added: [] }, mask: null, manual: form });
    backend({ report: null });
    renderReview();
    expect(await screen.findByText(t("manual.title"))).toBeInTheDocument();
    expect(screen.getByText("4B")).toBeInTheDocument();
  });

  it("drops the draft of a manual form once the study has a report", async () => {
    vi.mocked(loadDraft).mockResolvedValue({ savedAt: "2026-11-13T18:05", answers: { edits: { "wniosek.zalecenie": "stara" }, confirmed: [], added: [] }, mask: null, manual: blankForm() });
    backend();
    renderReview();
    expect(await screen.findByText("biopsja")).toBeInTheDocument();
    expect(screen.queryByText(t("manual.title"))).not.toBeInTheDocument();
    expect(screen.queryByText("stara")).not.toBeInTheDocument();
  });
});

// the endpoint fails until `fixed` is set, then answers as usual
function failing(path: string, answer: () => Response) {
  const state = { fixed: false };
  server.use(http.post(`${base}/${path}/`, () => (state.fixed ? undefined : answer())));
  return state;
}

describe("a save the backend didn't take", () => {
  it("says so with the reason and sends it again on retry", async () => {
    const sent = backend();
    const down = failing("approve-form", () => HttpResponse.error());
    const user = userEvent.setup();
    renderReview();
    await confirmEverything(user);

    const reason = t("api.unreachable", { url: window.location.origin });
    expect(await screen.findByRole("status")).toHaveTextContent(t("review.saveFailedToast", { n: reviewCase.studyNumber, reason }));
    expect(screen.getByText(t("review.saveFailed"))).toBeInTheDocument();

    down.fixed = true;
    await user.click(screen.getByRole("button", { name: t("review.saveRetry") }));
    await waitFor(() => expect(paths(sent)).toEqual(["approve-form"]));
    expect(screen.queryByText(t("review.saveFailed"))).not.toBeInTheDocument();
  });

  it("offers no retry when the backend refuses with a reason", async () => {
    backend();
    failing("approve-form", () => HttpResponse.json({ detail: "Przypadek zatwierdził już inny lekarz." }, { status: 409 }));
    const user = userEvent.setup();
    renderReview();
    await confirmEverything(user);

    expect(await screen.findByRole("status")).toHaveTextContent("Przypadek zatwierdził już inny lekarz.");
    expect(screen.getByText(t("review.saveFailed"))).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: t("review.saveRetry") })).not.toBeInTheDocument();
  });

  it("keeps the draft and doesn't call the case verified until the backend has it", async () => {
    const sent = backend();
    const down = failing("approve", () => new HttpResponse(null, { status: 502 }));
    const user = userEvent.setup();
    renderReview();
    await confirmEverything(user);
    await user.click(await button(t("review.mask.approve")));

    expect(await screen.findByText(t("review.saveFailed"))).toBeInTheDocument();
    expect(screen.queryByText(t("review.verified"))).not.toBeInTheDocument();
    expect(deleteDraft).not.toHaveBeenCalled();

    down.fixed = true;
    await user.click(screen.getByRole("button", { name: t("review.saveRetry") }));
    expect(await screen.findByText(t("review.verified"))).toBeInTheDocument();
    expect(paths(sent)).toEqual(["approve-form", "approve-mask", "approve"]);
    expect(deleteDraft).toHaveBeenCalledWith(radiologist.login, studyId);
  });

  it("leaves the mask waiting and retries it from the message", async () => {
    const sent = backend();
    const down = failing("approve-mask", () => new HttpResponse(null, { status: 500 }));
    const user = userEvent.setup();
    renderReview();
    await user.click(await button(t("review.mask.approve")));

    const message = await screen.findByRole("status");
    await waitFor(() => expect(message).toHaveTextContent(t("api.http", { status: 500 })));
    expect(screen.getByRole("button", { name: t("review.mask.approve") })).toBeInTheDocument();

    down.fixed = true;
    await user.click(within(message).getByRole("button", { name: t("review.retry") }));
    await waitFor(() => expect(paths(sent)).toEqual(["approve-mask"]));
    expect(await button(t("review.mask.unapprove"))).toBeInTheDocument();
  });
});
