import { afterEach, describe, expect, it, vi } from "vitest";

import { api } from "../api";

import { caseReport, extraction } from "../test/extraction";
import reviewCase from "../test/fixtures/review-case.json";
import queue from "../test/fixtures/review-queue.json";
import { capturePosts, http, HttpResponse, server } from "../test/server";
import { approveForm, approveMask, fetchCase, fetchQueue, unapproveMask } from "./api";

const studyId = reviewCase.studyId;

afterEach(() => {
  document.cookie = "csrftoken=; expires=Thu, 01 Jan 1970 00:00:00 GMT";
});

describe("fetchQueue", () => {
  it("returns the queue as the backend orders it", async () => {
    server.use(http.get("/api/review/queue/", () => HttpResponse.json(queue)));
    expect(await fetchQueue()).toEqual(queue);
  });
});

describe("fetchCase", () => {
  it("reads the report the backend sends", async () => {
    server.use(http.get(`/api/review/cases/${studyId}/`, () => HttpResponse.json(reviewCase)));
    const data = await fetchCase(studyId);
    expect(data).toMatchObject({ studyNumber: reviewCase.studyNumber, report: reviewCase.report, reportPending: false });
  });

  it("waits for the report while the worker hasn't read it", async () => {
    server.use(http.get(`/api/review/cases/${studyId}/`, () => HttpResponse.json({ ...reviewCase, report: "pending" })));
    expect(await fetchCase(studyId)).toMatchObject({ report: null, reportPending: true });
  });

  it("keeps a report in the worker's shape", async () => {
    const report = caseReport(extraction());
    server.use(http.get(`/api/review/cases/${studyId}/`, () => HttpResponse.json({ ...reviewCase, report })));
    expect(await fetchCase(studyId)).toMatchObject({ report, reportPending: false });
  });

  it("has nothing to wait for without a report", async () => {
    server.use(http.get(`/api/review/cases/${studyId}/`, () => HttpResponse.json({ ...reviewCase, report: null })));
    expect(await fetchCase(studyId)).toMatchObject({ report: null, reportPending: false });
  });
});

describe("approving", () => {
  it("sends the mask decision with the CSRF token from the cookie", async () => {
    document.cookie = "csrftoken=t0k3n";
    const sent = capturePosts(`/api/review/cases/${studyId}/approve-mask/`);
    await approveMask(studyId, { mask: "confirmed", edits: 0 });
    expect(sent).toEqual([{ path: `/api/review/cases/${studyId}/approve-mask/`, csrf: "t0k3n", body: { mask: "confirmed", edits: 0 } }]);
  });

  it("sends a corrected mask as a DICOM SEG file in the seg field", async () => {
    const post = vi.spyOn(api, "post");
    const sent = capturePosts(`/api/review/cases/${studyId}/approve-mask/`);
    const seg = new Blob(["DICM"], { type: "application/dicom" });
    await approveMask(studyId, { mask: "corrected", edits: 3 }, seg);

    expect(sent.map((s) => s.path)).toEqual([`/api/review/cases/${studyId}/approve-mask/`]);
    const form = post.mock.calls[0][1] as FormData;
    expect(form).toBeInstanceOf(FormData);
    expect((form.get("seg") as File).name).toBe("mask.dcm");
    expect((form.get("seg") as File).size).toBe(4);
    expect(form.get("edits")).toBe("3");
    post.mockRestore();
  });

  it("sends the approved report with the check of each field", async () => {
    const sent = capturePosts(`/api/review/cases/${studyId}/approve-form/`);
    const report = extraction({ wniosek: { birads: "4a", tekst: null, zalecenie: null } });
    const fields = { "zmiany.0.strona": "confirmed", "wniosek.birads": "corrected" } as const;
    await approveForm(studyId, { report, fields });
    expect(sent[0].body).toEqual({ report, fields });
  });

  it("takes the mask approval back with an empty POST", async () => {
    const sent = capturePosts(`/api/review/cases/${studyId}/unapprove-mask/`);
    await unapproveMask(studyId);
    expect(sent).toHaveLength(1);
    expect(sent[0].body).toBeNull();
  });
});
