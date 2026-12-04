import { useQueries, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";

import { useCan } from "../auth/AuthProvider";
import Panel from "../components/layout/Panel";
import { formatDate } from "../format";
import { t } from "../i18n";
import { queryKeys } from "../queryKeys";
import { listStudies, type StudyRow } from "../studies/api";
import Icon from "../viewer/icons";
import { fetchOverview, type Overview } from "./api";
import SizeChart from "./SizeChart";

const CLOSED_KEY = "maria.overview.historyClosed";

function readClosed() {
  try {
    return sessionStorage.getItem(CLOSED_KEY) === "1";
  } catch {
    return false;
  }
}

type Item = Pick<StudyRow, "id" | "studyDate" | "image" | "report">;
type Row = Item & { overview: Overview | undefined; failed: boolean };

// only a verified study has an overview to open and numbers to show
const isVerified = (image: StudyRow["image"]) => image === "saving" || !!image?.startsWith("verified");

const sizeOf = (overview: Overview | undefined) => (overview?.status === "verified" ? (overview.measurements?.largest.sizeMm ?? null) : null);

function Summary({ studyDate, image, report, overview, failed }: Row) {
  const size = sizeOf(overview);
  const birads = overview?.report?.accepted?.wniosek.birads;
  return (
    <>
      <b>{formatDate(studyDate)}</b>
      {overview && <span>{!birads && report === "missing" ? t("review.noReport") : `${t("field.birads")} ${birads?.toUpperCase() ?? "—"}`}</span>}
      {image && !isVerified(image) && <span>{t(`studies.image.${image}`)}</span>}
      {(overview || failed) && <span className="history__size">{size === null ? "—" : `${Math.round(size)} mm`}</span>}
    </>
  );
}

// the patient's studies, newest first, next to the one on screen
export default function StudyHistory({ current }: { current: Overview }) {
  const { search, state } = useLocation();
  const reviews = useCan()("review");
  const [closed, setClosed] = useState(readClosed);
  useEffect(() => {
    try {
      sessionStorage.setItem(CLOSED_KEY, closed ? "1" : "0");
    } catch {
      // it just won't be remembered
    }
  }, [closed]);

  const studies = useQuery({ queryKey: queryKeys.studies, queryFn: listStudies });
  const listed = studies.data ?? [];
  const shown: Item = {
    id: current.studyId,
    studyDate: current.studyDate,
    image: current.status === "saving" ? "saving" : "verified_unchanged",
    report: listed.find((row) => row.id === current.studyId)?.report ?? null,
  };
  // "—" stands for an unknown patient, not for one patient
  const others = current.patientId === "—" ? [] : listed.filter((row) => row.patientId === current.patientId && row.id !== current.studyId);
  const items = [shown, ...others].sort((a, b) => (b.studyDate ?? "").localeCompare(a.studyDate ?? ""));

  const overviews = useQueries({
    queries: items.map((item) => ({
      queryKey: queryKeys.overview(item.id, search),
      queryFn: () => fetchOverview(item.id),
      enabled: isVerified(item.image) && item.id !== current.studyId,
    })),
  });
  const rows: Row[] = items.map((item, i) => ({ ...item, overview: item.id === current.studyId ? current : overviews[i].data, failed: overviews[i].isError }));

  if (closed) {
    return (
      <button type="button" className="review__form-tab history-tab" title={t("history.show")} onClick={() => setClosed(false)}>
        <Icon name="showSide" />
        <span>{t("history.title")}</span>
        <b>{items.length}</b>
      </button>
    );
  }

  return (
    <div className="history">
      <Panel
        title={t("history.title")}
        aux={
          <button type="button" className="history__hide" title={t("history.hide")} aria-label={t("history.hide")} onClick={() => setClosed(true)}>
            <Icon name="hideSide" />
          </button>
        }
      >
        <ul className="history__list">
          {rows.map((row) => {
            const open = isVerified(row.image) ? "/badania" : reviews && row.image === "to_review" ? "/weryfikacja" : null;
            return (
              <li key={row.id}>
                {open ? (
                  <Link to={{ pathname: `${open}/${row.id}`, search }} state={state} aria-current={row.id === current.studyId ? "page" : undefined}>
                    <Summary {...row} />
                  </Link>
                ) : (
                  <div><Summary {...row} /></div>
                )}
              </li>
            );
          })}
        </ul>
        {studies.isError && (
          <p className="history__error" role="alert">
            {t("history.error")}{" "}
            <button type="button" className="link" onClick={() => studies.refetch()}>
              {t("review.retry")}
            </button>
          </p>
        )}
      </Panel>
      <SizeChart
        points={rows.flatMap(({ studyDate, overview }) => {
          const size = sizeOf(overview);
          const volume = overview?.status === "verified" ? (overview.measurements?.totalMl ?? null) : null;
          return studyDate && (size !== null || volume !== null) ? [{ date: studyDate, sizeMm: size, volumeMl: volume }] : [];
        })}
      />
    </div>
  );
}
