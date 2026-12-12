import type { CaseReport, Extraction, WireBreast, WireLesion, WireSide } from "./extraction";
import { pathKey, type Answers, type Path } from "./rows";

// The form of a study without a report, filled in by the radiologist from the images: the same
// fields as in a report, starting empty. The backend keeps it as a report with source "manual".

export const isManual = (report: CaseReport | null | undefined) => !!report && report.result.source === "manual" && !report.originalUrl;

const blankBreast = (): WireBreast => ({
  budowa: null,
  obrzek: null,
  zwapnienia: null,
  mikrozwapnienia: null,
  zmiany_ogniskowe: null,
  skora: { stan: null, naciek: null },
});

export const blankForm = (): Extraction => ({
  modalnosci: ["mri"],
  piersi: { lewa: blankBreast(), prawa: blankBreast() },
  zmiany: [],
  wezly: [],
  wniosek: { birads: null, tekst: null, zalecenie: null },
});

const blankLesion = (id: number, side: WireSide): WireLesion => ({
  id,
  strona: side,
  birads: null,
  obserwacje: [
    {
      modalnosc: "mri",
      lokalizacje: [],
      godzina: null,
      odleglosc_od_brodawki: null,
      typ: null,
      wymiary: null,
      glebokosc: null,
      ksztalt: null,
      brzeg: null,
      echogenicznosc: null,
      jednorodnosc: null,
      naciek_skory: null,
      cytat: "",
    },
  ],
  polaczenie_obserwacji: null,
});

export function withLesion(form: Extraction, side: WireSide): { form: Extraction; id: number } {
  const id = Math.max(0, ...form.zmiany.map((z) => z.id)) + 1;
  return { form: { ...form, zmiany: [...form.zmiany, blankLesion(id, side)] }, id };
}

export const withoutLesion = (form: Extraction, index: number): Extraction => ({ ...form, zmiany: form.zmiany.filter((_, i) => i !== index) });

// Answers are kept by path ("zmiany.1.birads"), so taking a lesion out drops its answers and moves
// those of the lesions after it one place up.
export function answersWithout(answers: Answers, index: number): Answers {
  const prefix: Path = ["zmiany"];
  const moved = (key: string): string | null => {
    const [list, at, ...rest] = key.split(".");
    if (list !== prefix[0] || Number(at) < index) return key;
    return Number(at) === index ? null : pathKey([...prefix, Number(at) - 1, ...rest]);
  };
  const keys = (list: string[]) => list.map(moved).filter((key): key is string => key !== null);
  return {
    edits: Object.fromEntries(
      Object.entries(answers.edits).flatMap(([key, value]) => {
        const to = moved(key);
        return to === null ? [] : [[to, value]];
      }),
    ),
    confirmed: keys(answers.confirmed),
    added: keys(answers.added),
  };
}
