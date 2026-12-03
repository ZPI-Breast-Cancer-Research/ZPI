import Panel from "../components/layout/Panel";
import { formatDate } from "../format";
import { t } from "../i18n";

interface Point {
  // ISO date
  date: string;
  size: number;
}

const WIDTH = 220;
const HEIGHT = 150;
const BASE = HEIGHT - 30;
// two numbers closer than this would run into each other
const ROOM = 24;

// the largest lesion over time, from the first study to the last; one measurement is not a line yet
export default function SizeChart({ points }: { points: Point[] }) {
  const sorted = [...points].sort((a, b) => a.date.localeCompare(b.date));
  const first = sorted[0];
  const last = sorted[sorted.length - 1];
  if (!first || first.date === last.date) return null;

  const from = Date.parse(first.date);
  const span = Date.parse(last.date) - from;
  const top = Math.max(...sorted.map((p) => p.size));
  const dots = sorted.map((p) => ({ ...p, x: 34 + ((Date.parse(p.date) - from) / span) * (WIDTH - 68), y: BASE - (p.size / top) * (BASE - 30) }));
  const fits = (i: number) => i === 0 || i === dots.length - 1 || (dots[i].x - dots[i - 1].x > ROOM && dots[i + 1].x - dots[i].x > ROOM);
  const label = sorted.map((p) => `${formatDate(p.date)}: ${Math.round(p.size)} mm`).join(", ");

  return (
    <Panel title={t("overview.largestSize")} aux="mm" className="history__chart">
      <svg viewBox={`0 0 ${WIDTH} ${HEIGHT}`} role="img" aria-label={label}>
        <path className="history__axis" d={`M12 ${BASE}H${WIDTH - 12}`} />
        <polyline points={dots.map((d) => `${d.x},${d.y}`).join(" ")} />
        {dots.map((d, i) => (
          <g key={d.date + i}>
            <circle cx={d.x} cy={d.y} r="4" />
            {fits(i) && (
              <text className="history__value" x={d.x} y={d.y - 11}>
                {Math.round(d.size)}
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
    </Panel>
  );
}
