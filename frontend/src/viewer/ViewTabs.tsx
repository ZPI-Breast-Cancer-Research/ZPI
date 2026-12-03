import { t } from "../i18n";

interface Props {
  show3d: boolean;
  onShow3d: (show: boolean) => void;
}

// the slices or the mask in 3D, each with a small picture of what it opens
export default function ViewTabs({ show3d, onShow3d }: Props) {
  return (
    <div className="view-tabs" role="group" aria-label={t("viewer.view")}>
      <button type="button" aria-pressed={!show3d} onClick={() => onShow3d(false)}>
        <svg viewBox="0 0 54 36" aria-hidden="true">
          <path className="view-tabs__slice" d="M4 4h28v28H4z M35 4h15v12.5H35z M35 19.5h15V32H35z" />
          <path className="view-tabs__outline" d="M15 18a4 3.6 0 1 0 8 0a4 3.6 0 1 0-8 0 M41 10.2a2 1.8 0 1 0 4 0a2 1.8 0 1 0-4 0 M41 25.8a2 1.8 0 1 0 4 0a2 1.8 0 1 0-4 0" />
        </svg>
        {t("viewer.slices")}
      </button>
      <button type="button" aria-pressed={show3d} onClick={() => onShow3d(true)}>
        <svg viewBox="0 0 54 36" aria-hidden="true">
          <path className="view-tabs__shade" d="M17 12c3-5 9-6 14-4s9 5 8 11-6 9-12 9-11-3-12-8 0-5 2-8z" />
          <path className="view-tabs__solid" d="M18 12c3-4 8-5 12-3s7 4 6 8-6 6-11 6-8-2-9-5 0-4 2-6z" />
        </svg>
        {t("viewer.3d")}
      </button>
    </div>
  );
}
