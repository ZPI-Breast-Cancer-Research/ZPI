import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { Route, Routes } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { User } from "../auth/api";
import { t } from "../i18n";
import type { Proposal, WeakCase } from "./api";
import extraction from "../test/fixtures/models-extraction.json";
import segmentation from "../test/fixtures/models-segmentation.json";
import { admin, renderScreen, researcher } from "../test/render";
import { capturePosts, http, HttpResponse, server } from "../test/server";
import ModelsPage from "../pages/ModelsPage";

const proposal: Proposal = {
  version: "demo-seg-1.2.0",
  replaces: segmentation.inUse.version,
  restore: false,
  author: { login: researcher.login, name: researcher.name, role: "researcher" },
  at: "2026-11-12",
  reason: "Lepszy Dice na zbiorze szpitalnym.",
  training: null,
  gate: null,
};

function renderModels(user: User, { route = "/modele", withProposal = false, weakest = segmentation.inUse.weakest as WeakCase[] | null } = {}) {
  server.use(
    http.get("/api/models/segmentation/", () =>
      HttpResponse.json({ ...segmentation, inUse: { ...segmentation.inUse, weakest }, proposal: withProposal ? proposal : null }),
    ),
    http.get("/api/models/extraction/", () => HttpResponse.json(extraction)),
  );
  renderScreen(
    <Routes>
      <Route path="modele" element={<ModelsPage module="segmentation" />} />
      <Route path="modele/ekstrakcja" element={<ModelsPage module="extraction" />} />
    </Routes>,
    { route, user },
  );
}

describe("ModelsPage", () => {
  it("shows the segmentation version in use and says training runs", async () => {
    renderModels(researcher);
    expect(await screen.findByRole("heading", { name: t("models.inUse.title", { v: segmentation.inUse.version }) })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: new RegExp(t("models.trainingNow")) })).toBeInTheDocument();
  });

  it("reads the extraction model the backend sends today", async () => {
    renderModels(researcher, { route: "/modele/ekstrakcja" });
    expect(await screen.findByRole("heading", { name: t("models.ext.inUse", { v: extraction.version, model: extraction.llmModel }) })).toBeInTheDocument();
  });

  it.each([
    { user: researcher, href: "/badania?badanie=s42" },
    { user: admin, href: "/badania/s42" },
  ])("links the weakest study for the $user.role to $href", async ({ user, href }) => {
    renderModels(user, { weakest: [{ studyId: "s42", studyNumber: "0042", dice: 0.31 }] });
    expect(await screen.findByRole("link", { name: t("models.weakest.study", { n: "0042" }) })).toHaveAttribute("href", href);
  });

  it("says when the models can't be loaded", async () => {
    server.use(
      http.get("/api/models/segmentation/", () => HttpResponse.json({ detail: "MLflow nie odpowiada." }, { status: 503 })),
      http.get("/api/models/extraction/", () => HttpResponse.json(extraction)),
    );
    renderScreen(<ModelsPage module="segmentation" />, { route: "/modele", user: admin });
    expect(await screen.findByText(t("models.error"))).toBeInTheDocument();
  });
});

describe("a proposed version", () => {
  it("waits for the admin, and its author can withdraw it", async () => {
    const sent = capturePosts(`/api/models/${proposal.version}/withdraw/`);
    renderModels(researcher, { withProposal: true });
    expect(await screen.findByText(t("models.proposal.waiting"))).toBeInTheDocument();
    expect(screen.getByRole("link", { name: new RegExp(t("models.tab.waiting")) })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: t("models.promote", { v: proposal.version }) })).not.toBeInTheDocument();

    await userEvent.click(screen.getByRole("button", { name: t("models.proposal.withdraw") }));
    await waitFor(() => expect(sent).toHaveLength(1));
  });

  it("is approved by the admin", async () => {
    const sent = capturePosts(`/api/models/${proposal.version}/promote/`);
    renderModels(admin, { withProposal: true });
    await userEvent.click(await screen.findByRole("button", { name: t("models.promote", { v: proposal.version }) }));
    await waitFor(() => expect(sent).toHaveLength(1));
    expect(sent[0].body).toEqual({ reason: null });
  });

  it("is rejected only with a reason", async () => {
    const sent = capturePosts(`/api/models/${proposal.version}/reject/`);
    const user = userEvent.setup();
    renderModels(admin, { withProposal: true });
    await user.click(await screen.findByRole("button", { name: t("models.reject") }));
    const confirm = screen.getByRole("button", { name: t("models.reject.confirm", { v: proposal.version }) });
    expect(confirm).toBeDisabled();

    await user.type(screen.getByLabelText(t("models.reject.reason")), "Gorszy HD95.");
    await user.click(confirm);
    await waitFor(() => expect(sent[0]?.body).toEqual({ reason: "Gorszy HD95." }));
  });

  it("says why a decision didn't go through", async () => {
    server.use(http.post(`/api/models/${proposal.version}/promote/`, () => HttpResponse.json({ detail: "Wersja jest już w użyciu." }, { status: 409 })));
    renderModels(admin, { withProposal: true });
    await userEvent.click(await screen.findByRole("button", { name: t("models.promote", { v: proposal.version }) }));
    expect(await screen.findByRole("status")).toHaveTextContent(t("models.action.failed", { why: "Wersja jest już w użyciu." }));
  });
});

describe("an endpoint the backend doesn't have yet", () => {
  it("says so instead of claiming the gate wasn't computed", async () => {
    server.use(http.get("/api/models/:version/gate/", () => new HttpResponse("<!doctype html><title>Not Found</title>", { status: 404, headers: { "Content-Type": "text/html" } })));
    renderModels(admin);
    const [restore] = await screen.findAllByRole("button", { name: t("models.use") });
    await userEvent.click(restore);
    expect(await screen.findByText(t("models.gate.loadFailed", { why: t("api.notAvailable") }))).toBeInTheDocument();
    expect(screen.queryByText(t("models.gate.pending"))).not.toBeInTheDocument();
  });
});

describe("the quality gate of a fine-tuned version", () => {
  it("shows each condition, the hospital one too, and which failed", async () => {
    server.use(
      http.get("/api/models/:version/gate/", () =>
        HttpResponse.json([
          { rule: "dice_not_lower", threshold: 0.01, value: 0.61, baseline: 0.76, studyNumber: null, passed: false },
          { rule: "hospital_dice_not_lower", threshold: 0.01, value: null, baseline: null, studyNumber: null, passed: null },
          { rule: "no_large_drop", threshold: 0.1, value: null, baseline: null, studyNumber: null, passed: null },
        ]),
      ),
    );
    renderModels(admin);
    const [restore] = await screen.findAllByRole("button", { name: t("models.use") });
    await userEvent.click(restore);
    expect(await screen.findByText(t("models.gate.title", { passed: 0, n: 3 }))).toBeInTheDocument();
    expect(screen.getByText(t("models.gate.hospital_dice_not_lower", { threshold: "0,01" }), { exact: false })).toBeInTheDocument();
    expect(screen.getByText(t("models.gate.failed"))).toBeInTheDocument();
  });
});

describe("an extraction version", () => {
  const draft = extraction.models.find((v) => v.status === "new")!;
  const candidate = {
    ...draft,
    status: "candidate",
    editable: false,
    proposedBy: { login: researcher.login, name: researcher.name },
    proposedAt: "2026-11-20",
    reason: "Więcej przykładów z BI-RADS we wniosku.",
  };
  const withProposal = () =>
    server.use(http.get("/api/models/extraction/", () => HttpResponse.json({ ...extraction, models: extraction.models.map((v) => (v.version === draft.version ? candidate : v)) })));

  it("is proposed by a researcher with a reason", async () => {
    const sent = capturePosts(`/api/models/extraction/versions/${draft.version}/propose/`);
    const user = userEvent.setup();
    renderModels(researcher, { route: "/modele/ekstrakcja" });
    await user.click(await screen.findByRole("button", { name: t("models.propose") }));
    await user.type(screen.getByLabelText(t("models.dialog.reason")), "Lepszy BI-RADS.");
    await user.click(screen.getByRole("button", { name: t("models.dialog.send") }));
    await waitFor(() => expect(sent[0]?.body).toEqual({ reason: "Lepszy BI-RADS." }));
  });

  it("starts as a new draft", async () => {
    const sent = capturePosts("/api/models/extraction/versions/");
    renderModels(researcher, { route: "/modele/ekstrakcja" });
    await userEvent.click(await screen.findByRole("button", { name: t("models.ext.new") }));
    await waitFor(() => expect(sent).toHaveLength(1));
  });

  it("is put in use by the admin", async () => {
    const sent = capturePosts(`/api/models/extraction/versions/${draft.version}/promote/`);
    renderModels(admin, { route: "/modele/ekstrakcja" });
    withProposal();
    await userEvent.click(await screen.findByRole("button", { name: t("models.ext.approve", { v: draft.version }) }));
    await waitFor(() => expect(sent).toHaveLength(1));
  });

  it("waits for the admin, and its author can withdraw it", async () => {
    const sent = capturePosts(`/api/models/extraction/versions/${draft.version}/withdraw/`);
    renderModels(researcher, { route: "/modele/ekstrakcja" });
    withProposal();
    expect(await screen.findByText(t("models.proposal.waiting"))).toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: t("models.proposal.withdraw") }));
    await waitFor(() => expect(sent).toHaveLength(1));
  });
});
