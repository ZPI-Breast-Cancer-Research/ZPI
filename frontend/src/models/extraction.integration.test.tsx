import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { User } from "../auth/api";
import { t } from "../i18n";
import type { Extraction } from "../review/extraction";
import extraction from "../test/fixtures/models-extraction.json";
import segmentation from "../test/fixtures/models-segmentation.json";
import { admin, renderScreen, researcher } from "../test/render";
import { capturePosts, http, HttpResponse, server } from "../test/server";
import ModelsPage from "../pages/ModelsPage";
import { fetchExtraction, type FewShotExample, type VersionConfig } from "./extraction";

const draft = extraction.models.find((v) => v.status === "new")!;
const versionUrl = `/api/models/extraction/versions/${draft.version}/`;

// a made-up report with one lesion, as the worker returns it
const output: Extraction = {
  modalnosci: ["usg"],
  piersi: {
    lewa: { budowa: null, obrzek: null, zwapnienia: null, mikrozwapnienia: null, zmiany_ogniskowe: null, skora: { stan: null, naciek: null } },
    prawa: { budowa: null, obrzek: null, zwapnienia: null, mikrozwapnienia: null, zmiany_ogniskowe: null, skora: { stan: null, naciek: null } },
  },
  zmiany: [
    {
      id: 1,
      strona: "lewa",
      birads: "3",
      polaczenie_obserwacji: null,
      obserwacje: [
        {
          modalnosc: "usg",
          lokalizacje: [],
          godzina: "2",
          odleglosc_od_brodawki: null,
          typ: "ognisko",
          wymiary: { wartosci: [8, 6], jednostka: "mm", kwalifikator: "dokładny" },
          glebokosc: null,
          ksztalt: "owalny",
          brzeg: "obwiedziony",
          echogenicznosc: "hipoechogeniczna",
          jednorodnosc: null,
          naciek_skory: null,
          cytat: "ognisko hipoechogeniczne owalne",
        },
      ],
    },
  ],
  wezly: [],
  wniosek: { birads: "3", tekst: "BI-RADS 3.", zalecenie: null },
};

const report = "USG piersi lewej\nNa godz. 2 ognisko hipoechogeniczne owalne, 8 x 6 mm.\nBI-RADS 3.";

const config: VersionConfig = {
  version: draft.version,
  name: "extraction",
  status: "new",
  llmModel: "bielik-4.5b-v3.0-instruct",
  promptVersion: "v6",
  structuredOutput: true,
  fewShotExamples: [{ report, output, report_id: 7 }],
  editable: true,
};

function renderExtraction(user: User = researcher, overview: object = extraction) {
  server.use(
    http.get("/api/models/segmentation/", () => HttpResponse.json(segmentation)),
    http.get("/api/models/extraction/", () => HttpResponse.json(overview)),
  );
  renderScreen(
    <Routes>
      <Route path="modele/ekstrakcja" element={<ModelsPage module="extraction" />} />
    </Routes>,
    { route: "/modele/ekstrakcja", user },
  );
}

// the draft dialog of `draft`, with the LLM server's models (or its failure)
async function openDraft(models: string[] | null = ["bielik-4.5b-v3.0-instruct", "bielik-11b-v2.6-instruct"]) {
  const patches: unknown[] = [];
  server.use(
    http.get(versionUrl, () => HttpResponse.json(config)),
    http.patch(versionUrl, async ({ request }) => {
      const body = await request.json();
      patches.push(body);
      return HttpResponse.json({ ...config, ...(body as object) });
    }),
    http.get("/api/models/extraction/llm-models/", () =>
      models ? HttpResponse.json(models) : HttpResponse.json({ detail: "Serwer modelu nie odpowiada." }, { status: 503 }),
    ),
  );
  const user = userEvent.setup();
  renderExtraction();
  await user.click(await screen.findByRole("button", { name: t("models.ext.edit") }));
  const dialog = await screen.findByRole("dialog", { name: t("models.draft.title", { v: draft.version }) });
  await within(dialog).findByText(t("models.draft.examples", { n: 1 }));
  return { user, dialog, patches };
}

describe("the draft of an extraction version", () => {
  it("sends only what changed", async () => {
    const { user, dialog, patches } = await openDraft();
    const save = within(dialog).getByRole("button", { name: t("models.draft.save") });
    expect(save).toBeDisabled();

    const picker = within(dialog).getByRole("button", { name: t("models.ext.llm") });
    expect(picker).toHaveTextContent(config.llmModel);
    await user.click(picker);
    await user.click(await screen.findByRole("option", { name: "bielik-11b-v2.6-instruct" }));
    await user.click(within(dialog).getByRole("checkbox", { name: t("models.draft.structured") }));
    await user.click(save);

    await waitFor(() => expect(patches).toEqual([{ llm_model: "bielik-11b-v2.6-instruct", structured_output: false }]));
  });

  it("removes an example and saves the shorter list", async () => {
    const { user, dialog, patches } = await openDraft();
    expect(within(dialog).getByText("USG piersi lewej")).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: t("models.draft.remove") }));
    expect(within(dialog).getByText(t("models.examples.none"))).toBeInTheDocument();
    await user.click(within(dialog).getByRole("button", { name: t("models.draft.save") }));

    await waitFor(() => expect(patches).toEqual([{ few_shot_examples: [] }]));
  });

  it("adds a verified report as an example", async () => {
    const added = { report: "USG piersi prawej\nTorbiel prosta 5 mm.", output, report_id: 42 };
    const sent: unknown[] = [];
    const { user, dialog } = await openDraft();
    server.use(
      http.post(`${versionUrl}examples/`, async ({ request }) => {
        sent.push(await request.json());
        return HttpResponse.json({ ...config, fewShotExamples: [...config.fewShotExamples, added] });
      }),
    );

    const field = within(dialog).getByLabelText(t("models.draft.addFromReport"));
    await user.type(field, "4x2");
    expect(field).toHaveValue("42");
    await user.click(within(dialog).getByRole("button", { name: t("models.draft.add") }));

    expect(await within(dialog).findByText("USG piersi prawej")).toBeInTheDocument();
    expect(within(dialog).getByText(t("models.draft.examples", { n: 2 }))).toBeInTheDocument();
    expect(field).toHaveValue("");
    expect(sent).toEqual([{ report_id: 42 }]);
  });

  it("lets the model be typed when the LLM server can't list its models", async () => {
    const { user, dialog, patches } = await openDraft(null);
    expect(within(dialog).getByText(t("models.draft.llmUnavailable", { why: "Serwer modelu nie odpowiada." }))).toBeInTheDocument();

    const field = within(dialog).getByLabelText(t("models.ext.llm"));
    await user.clear(field);
    const save = within(dialog).getByRole("button", { name: t("models.draft.save") });
    expect(save).toBeDisabled(); // a draft without a model can't be saved

    await user.type(field, "  qwen3-4b ");
    await user.click(save);
    await waitFor(() => expect(patches).toEqual([{ llm_model: "qwen3-4b" }]));
  });

  it("says why the backend refused the change and stays open", async () => {
    const { user, dialog } = await openDraft();
    server.use(http.patch(versionUrl, () => HttpResponse.json({ detail: "Wersja jest już zaproponowana." }, { status: 409 })));

    await user.click(within(dialog).getByRole("checkbox", { name: t("models.draft.structured") }));
    await user.click(within(dialog).getByRole("button", { name: t("models.draft.save") }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent(t("models.action.failed", { why: "Wersja jest już zaproponowana." }));
    expect(dialog).toBeVisible();
  });

  it("says when the version can't be loaded", async () => {
    server.use(
      http.get(versionUrl, () => HttpResponse.json({ detail: "MLflow nie odpowiada." }, { status: 503 })),
      http.get("/api/models/extraction/llm-models/", () => HttpResponse.json([])),
    );
    const user = userEvent.setup();
    renderExtraction();
    await user.click(await screen.findByRole("button", { name: t("models.ext.edit") }));
    expect(await screen.findByText(t("models.action.failed", { why: "MLflow nie odpowiada." }))).toBeInTheDocument();
  });
});

describe("the few-shot examples of a version", () => {
  const examples: FewShotExample[] = [
    { id: "01", title: "USG, jedna zmiana", report, output, isNew: false },
    { id: "02", title: "USG, torbiel", report: "USG piersi prawej\nTorbiel prosta 5 mm.", output: { ...output, zmiany: [] }, isNew: true },
  ];
  const fewShotUrl = `/api/models/extraction/few-shot/${draft.version}/`;

  async function openExamples() {
    const user = userEvent.setup();
    renderExtraction();
    const [row] = await screen.findAllByRole("row", { name: new RegExp(draft.version) });
    await user.click(within(row).getByRole("button", { name: t("models.ext.show", { n: draft.fewShot }) }));
    return { user, dialog: await screen.findByRole("dialog", { name: t("models.examples.title", { v: draft.version }) }) };
  }

  it("shows each example's report and the answer the model should give", async () => {
    server.use(http.get(fewShotUrl, () => HttpResponse.json(examples)));
    const { user, dialog } = await openExamples();

    const first = await within(dialog).findByRole("button", { name: "USG, jedna zmiana" });
    expect(first).toHaveAttribute("aria-pressed", "true");
    expect(within(dialog).getByRole("button", { name: new RegExp(`USG, torbiel.*${t("models.examples.new")}`) })).toBeInTheDocument();
    expect(within(dialog).getByText(t("models.examples.lesion", { n: 1 }))).toBeInTheDocument();
    expect(within(dialog).getByText(/8 [×x] 6 mm/)).toBeInTheDocument();

    await user.click(within(dialog).getByRole("tab", { name: "JSON" }));
    expect(within(dialog).getByText(/"cytat": "ognisko hipoechogeniczne owalne"/)).toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: /USG, torbiel/ }));
    expect(within(dialog).getByText(/Torbiel prosta 5 mm/)).toBeInTheDocument();
  });

  it("says when the version has none", async () => {
    server.use(http.get(fewShotUrl, () => HttpResponse.json([])));
    const { dialog } = await openExamples();
    expect(await within(dialog).findByText(t("models.examples.none"))).toBeInTheDocument();
  });

  it("says when they can't be loaded", async () => {
    server.use(http.get(fewShotUrl, () => HttpResponse.json({ detail: "MLflow nie odpowiada." }, { status: 503 })));
    const { dialog } = await openExamples();
    expect(await within(dialog).findByText(t("models.examples.loadFailed", { why: "MLflow nie odpowiada." }))).toBeInTheDocument();
  });
});

describe("a proposed extraction version", () => {
  const candidate = {
    ...draft,
    status: "candidate",
    editable: false,
    proposedBy: { login: researcher.login, name: researcher.name },
    proposedAt: "2026-11-20",
    reason: "Więcej przykładów z BI-RADS we wniosku.",
  };
  const withProposal = { ...extraction, models: extraction.models.map((v) => (v.version === draft.version ? candidate : v)) };

  it("is rejected by the admin only with a reason", async () => {
    const sent = capturePosts(`${versionUrl}reject/`);
    const user = userEvent.setup();
    renderExtraction(admin, withProposal);
    await user.click(await screen.findByRole("button", { name: t("models.reject") }));
    const confirm = screen.getByRole("button", { name: t("models.reject.confirm", { v: draft.version }) });
    expect(confirm).toBeDisabled();

    await user.type(screen.getByLabelText(t("models.reject.reason")), "Gorszy BI-RADS.");
    await user.click(confirm);
    await waitFor(() => expect(sent[0]?.body).toEqual({ reason: "Gorszy BI-RADS." }));
  });
});

describe("fetchExtraction", () => {
  it("reads the backend's versions into the screen's", async () => {
    server.use(http.get("/api/models/extraction/", () => HttpResponse.json(extraction)));
    const data = await fetchExtraction();

    expect(data.versions.map((v) => v.status)).toEqual(["new", "in_use", "retired"]);
    expect(data.inUse).toMatchObject({ version: extraction.version, since: extraction.since, verified: 10, corrected: 2 });
    expect(data.inUse?.approvedBy).toEqual({ login: "admin", name: "Admin" });
    expect(data.proposal).toBeNull();
    expect(data.fields[0]).toEqual({ field: "BI-RADS", accuracy: null, corrected: 0.3 });
  });

  it("fills what an older backend leaves out", async () => {
    server.use(
      http.get("/api/models/extraction/", () =>
        HttpResponse.json({
          version: null,
          since: null,
          examplePool: 0,
          verifiedDescriptions: 0,
          failedDescriptions: 0,
          correctedDescriptions: 0,
          fields: [],
          models: [
            { version: "2", status: "candidate", createdAt: null, activatedAt: null },
            { version: "1", status: "archived", createdAt: null, activatedAt: "2026-09-01" },
            { version: "0", status: "something-new", createdAt: null, activatedAt: null },
          ],
        }),
      ),
    );
    const data = await fetchExtraction();

    expect(data.inUse).toBeNull();
    expect(data.versions.map((v) => v.status)).toEqual(["proposed", "retired", "new"]);
    expect(data.versions[0]).toMatchObject({ llmModel: "", structuredOutput: true, examples: 0, editable: false, restore: false });
    expect(data.versions[1].periods).toEqual([{ from: "2026-09-01", to: null }]);
    expect(data.versions[2].editable).toBe(true);
    expect(data.proposal).toMatchObject({ version: { version: "2" }, replaces: null, author: { name: "—" }, reason: "" });
  });
});
