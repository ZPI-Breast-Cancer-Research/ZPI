import { describe, expect, it } from "vitest";

import { caseReport } from "../test/extraction";
import { answersWithout, blankForm, isManual, withLesion, withoutLesion } from "./manual";

describe("a form filled in by hand", () => {
  it("starts with no values and no lesions", () => {
    const form = blankForm();
    expect(form.zmiany).toEqual([]);
    expect(form.wniosek).toEqual({ birads: null, tekst: null, zalecenie: null });
    expect(form.piersi.lewa.budowa).toBeNull();
  });

  it("gives every added lesion its own id, also after one was removed", () => {
    const first = withLesion(blankForm(), "prawa");
    const second = withLesion(first.form, "lewa");
    const third = withLesion(withoutLesion(second.form, 0), "lewa");
    expect([first.id, second.id, third.id]).toEqual([1, 2, 3]);
    expect(third.form.zmiany.map((z) => [z.id, z.strona])).toEqual([[2, "lewa"], [3, "lewa"]]);
  });

  it("moves the answers of the later lesions when one is removed", () => {
    const left = answersWithout(
      {
        edits: { "zmiany.0.birads": "2", "zmiany.1.birads": "4a", "zmiany.2.birads": "5", "wniosek.birads": "5" },
        confirmed: ["zmiany.1.strona", "zmiany.2.strona", "piersi.lewa.budowa"],
        added: ["zmiany.2.obserwacje.0.godzina"],
      },
      1,
    );
    expect(left).toEqual({
      edits: { "zmiany.0.birads": "2", "zmiany.1.birads": "5", "wniosek.birads": "5" },
      confirmed: ["zmiany.1.strona", "piersi.lewa.budowa"],
      added: ["zmiany.1.obserwacje.0.godzina"],
    });
  });

  it("is told apart from a report read by the worker", () => {
    const report = caseReport();
    expect(isManual(report)).toBe(false);
    expect(isManual({ ...report, result: { ...report.result, source: "manual" } })).toBe(true);
    expect(isManual(null)).toBe(false);
  });
});
