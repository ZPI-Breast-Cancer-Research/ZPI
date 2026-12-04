import { describe, expect, it } from "vitest";

import { keysToClear } from "./draft";

describe("keysToClear", () => {
  it("takes the drafts of the person signing out and the old ones without an owner", () => {
    const keys = ["demo.radiologist/12", "demo.radiologist/40", "other.doctor/12", "7"];

    expect(keysToClear(keys, "demo.radiologist")).toEqual(["demo.radiologist/12", "demo.radiologist/40", "7"]);
  });

  it("does not take a login that only starts the same", () => {
    expect(keysToClear(["demo.radiologist2/12"], "demo.radiologist")).toEqual([]);
  });
});
