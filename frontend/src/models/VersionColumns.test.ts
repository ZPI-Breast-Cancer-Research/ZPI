import { describe, expect, it } from "vitest";

import { formatDecimal, formatOneDecimal } from "../format";
import { step } from "./VersionColumns";

describe("step", () => {
  it("signs the difference the way it reads", () => {
    expect(step(0.76, 0.77, formatDecimal)).toBe("+0,01");
    expect(step(17.9, 16.8, (n) => `${formatOneDecimal(n)} mm`)).toBe("−1,1 mm");
  });

  it("says nothing when the shown values are the same or one is missing", () => {
    expect(step(0.761, 0.759, formatDecimal)).toBeNull();
    expect(step(null, 0.77, formatDecimal)).toBeNull();
  });
});
