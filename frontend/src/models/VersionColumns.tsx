import type { ReactNode } from "react";

import { t } from "../i18n";

export interface VersionRow {
  label: string;
  inUse: ReactNode;
  proposed: ReactNode;
  // how the proposal differs, in small print
  step?: string | null;
}

// "+0,01" / "−1,1 mm"; nothing when the shown values are the same
export function step(before: number | null, after: number | null, format: (n: number) => string): string | null {
  if (before === null || after === null) return null;
  const shown = format(Math.abs(after - before));
  if (shown === format(0)) return null;
  return `${after > before ? "+" : "−"}${shown}`;
}

// "Propozycja" before the first " · " in pink, as in the versions table
export function toned(title: string): ReactNode {
  const at = title.indexOf(" · ");
  if (at < 0) return title;
  return (
    <>
      <span className="models__tone">{title.slice(0, at)}</span>
      {title.slice(at)}
    </>
  );
}

function Column({ name, note, proposal, rows }: { name: string; note: string; proposal: boolean; rows: VersionRow[] }) {
  return (
    <div className={proposal ? "models__version models__version--proposal" : "models__version"}>
      <p className="models__version-name">
        <b>{name}</b>
        <span>{note}</span>
      </p>
      <dl>
        {rows.map((row) => (
          <div key={row.label} className="models__metric">
            <dt>{row.label}</dt>
            <dd>
              {proposal ? row.proposed : row.inUse}
              {proposal && row.step && <small>{row.step}</small>}
            </dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

// the version in use and the proposed one side by side
export default function VersionColumns({ inUse, proposed, rows }: { inUse: string | null; proposed: string; rows: VersionRow[] }) {
  return (
    <div className="models__versions">
      {inUse && <Column name={inUse} note={t("models.status.in_use")} proposal={false} rows={rows} />}
      <Column name={proposed} note={t("models.status.proposed")} proposal rows={rows} />
    </div>
  );
}
