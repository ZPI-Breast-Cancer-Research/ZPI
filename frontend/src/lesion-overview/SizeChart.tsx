import { useState } from "react";

import Panel from "../components/layout/Panel";
import { formatDate, formatDecimal, formatNumber, formatPercent } from "../format";
import { t, type MessageKey } from "../i18n";

export interface Point {
  // ISO date
  date: string;
  // the largest lesion's longest diameter
  sizeMm: number | null;
  // every part of the mask together
  volumeMl: number | null;
}

type Measure = "size" | "volume";

const MEASURES: Record<Measure, { title: MessageKey; unit: string; of: (p: Point) => number | null; label: (v: number) => string; full: (v: number) => string }> = {
  size: {
    title: "overview.largestSize",
    unit: "mm",
    of: (p) => p.sizeMm,
    label: (v) => String(Math.round(v)),
    full: (v) => `${Math.round(v)} mm`,
  },
  // the volume follows growth or shrinking better than one diameter: a lesion grows in every direction
  volume: {
    title: "overview.volumeTotal",
    unit: "cm³",
    of: (p) => p.volumeMl,
    label: (v) => formatNumber(v),
    full: (v) => `${formatDecimal(v)} cm³`,
  },
};

const WIDTH = 220;
const HEIGHT = 150;
const BASE = HEIGHT - 30;
// two numbers closer than this would run into each other
const ROOM = 24;

// the largest lesion's size or the volume over time, from the first study to the last; one measurement is not a line yet
export default function SizeChart({ points }: { points: Point[] }) {
  const [measure, setMeasure] = useState<Measure>("size");
  const { title, unit, of, label, full } = MEASURES[measure];
  const sorted = points
    .flatMap((p) => {
      const value = of(p);
      return value === null ? [] : [{ date: p.date, value }];
    })
    .sort((a, b) => a.date.localeCompare(b.date));
  // the chart stays when only one of the measures has two studies, so the switch can come back
  const enough = (m: Measure) => new Set(points.filter((p) => MEASURES[m].of(p) !== null).map((p) => p.date)).size > 1;
  if (!enough("size") && !enough("volume")) return null;

  const switcher = (
    <span className="history__measures">
      {(Object.keys(MEASURES) as Measure[]).map((m) => (
        <button key={m} type="button" aria-pressed={m === measure} disabled={!enough(m)} onClick={() => setMeasure(m)}>
          {MEASURES[m].unit}
        </button>
      ))}
    </span>
  );

  const first = sorted[0];
  const last = sorted[sorted.length - 1];
  if (!first || first.date === last.date) {
    return (
      <Panel title={t(title)} aux={switcher} className="history__chart">
        <p className="history__change">{t("history.notEnough")}</p>
      </Panel>
    );
  }

  const from = Date.parse(first.date);
  const span = Date.parse(last.date) - from;
  const top = Math.max(...sorted.map((p) => p.value));
  const dots = sorted.map((p) => ({ ...p, x: 34 + ((Date.parse(p.date) - from) / span) * (WIDTH - 68), y: BASE - (top ? p.value / top : 0) * (BASE - 30) }));
  const fits = (i: number) => i === 0 || i === dots.length - 1 || (dots[i].x - dots[i - 1].x > ROOM && dots[i + 1].x - dots[i].x > ROOM);
  const description = sorted.map((p) => `${formatDate(p.date)}: ${full(p.value)}`).join(", ");
  // from the first study to the last; a lesion that was not there has no percentage
  const change = first.value ? (last.value - first.value) / first.value : null;

  return (
    <Panel title={t(title)} aux={switcher} className="history__chart">
      <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={description}>
        <path className="history__axis" d={`M12 ${BASE}H${WIDTH - 12}`} />
        <polyline points={dots.map((d) => `${d.x},${d.y}`).join(" ")} />
        {dots.map((d, i) => (
          <g key={d.date + i}>
            <circle cx={d.x} cy={d.y} r="4" />
            {fits(i) && (
              <text className="history__value" x={d.x} y={d.y - 11}>
                {label(d.value)}
              </text>
            )}
          </g>
        ))}
        {[dots[0], dots[dots.length - 1]].map((d) => (
          <text key={d.date} x={d.x} y={HEIGHT - 11}>
            {formatDate(d.date).slice(3)}
          </text>
        ))}
      </svg>
      {change !== null && (
        <p className="history__change">
          {t("history.change", { change: `${change > 0 ? "+" : ""}${formatPercent(change)}`, unit })}
        </p>
      )}
    </Panel>
  );
}
