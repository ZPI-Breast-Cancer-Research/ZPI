import { afterEach, describe, expect, it, vi } from "vitest";

import { findSeries } from "./dicomweb";

// the loader needs a browser with workers; only its metadata store is used here
vi.mock("@cornerstonejs/dicom-image-loader", () => ({ wadors: { metaDataManager: { add: () => undefined } } }));

interface FakeSeries {
  uid: string;
  description: string;
  // images at each slice position, more than one when the series holds several phases
  phases?: number;
  slices?: number;
  rows?: number;
}

const value = (...v: unknown[]) => ({ Value: v });

function images({ phases = 1, slices = 3, rows = 4 }: FakeSeries) {
  return Array.from({ length: phases * slices }, (_, n) => ({
    "00080032": value(`10000${Math.floor(n / slices)}`),
    "00200013": value(n + 1),
    "00200032": value(0, 0, (n % slices) * 2),
    "00200037": value(1, 0, 0, 0, 1, 0),
    "00280010": value(rows),
    "00280011": value(rows),
    "00280030": value(0.7, 0.7),
  }));
}

let studies = 0;

// a study of its own for every test, as the module keeps what it has read
function study(...series: FakeSeries[]) {
  const uid = `1.2.${++studies}`;
  vi.stubGlobal("fetch", async (url: string) => {
    const of = series.find((s) => url.endsWith(`/studies/${uid}/series/${s.uid}/metadata`));
    const body = of
      ? images(of)
      : series.map((s) => ({ "00080060": value("MR"), "0020000E": value(s.uid), "0008103E": value(s.description) }));
    return new Response(JSON.stringify(body));
  });
  return uid;
}

afterEach(() => vi.unstubAllGlobals());

describe("findSeries", () => {
  it("finds both phases after contrast among separate series", async () => {
    const uid = study(
      { uid: "pre", description: "ax 3d dyn" },
      { uid: "ph2", description: "Ph2/ax 3d dyn" },
      { uid: "ph1", description: "Ph1/ax 3d dyn" },
      { uid: "ph3", description: "Ph3/ax 3d dyn" },
    );
    expect(await findSeries(uid)).toEqual({ pre: "pre", post: "ph1", post2: "ph2" });
  });

  it("does not take the second pass for the phase before contrast", async () => {
    const uid = study(
      { uid: "pre", description: "ax dyn pre" },
      { uid: "first", description: "ax dyn 1st pass" },
      { uid: "second", description: "ax dyn 2nd pass" },
    );
    expect(await findSeries(uid)).toEqual({ pre: "pre", post: "first", post2: "second" });
  });

  it("takes the phases of one series in order of time", async () => {
    expect(await findSeries(study({ uid: "all", description: "Dynamic-3dfgre", phases: 4 }))).toEqual({ pre: "all|0", post: "all|1", post2: "all|2" });
  });

  it("has no second phase when the series holds two", async () => {
    expect(await findSeries(study({ uid: "all", description: "Dynamic-3dfgre", phases: 2 }))).toEqual({ pre: "all|0", post: "all|1" });
  });

  it("leaves out another scan after contrast with other slices", async () => {
    const uid = study(
      { uid: "pre", description: "ax pre" },
      { uid: "post", description: "ax post" },
      { uid: "sagittal", description: "sag post", slices: 5, rows: 8 },
    );
    expect(await findSeries(uid)).toEqual({ pre: "pre", post: "post" });
  });

  it("keeps a subtraction apart from the phases", async () => {
    const uid = study(
      { uid: "pre", description: "ax pre" },
      { uid: "post", description: "ax post 1" },
      { uid: "sub", description: "ax post sub" },
    );
    expect(await findSeries(uid)).toEqual({ pre: "pre", post: "post", sub: "sub" });
  });
});
