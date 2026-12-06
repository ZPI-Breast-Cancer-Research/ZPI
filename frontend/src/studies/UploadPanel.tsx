import Panel from "../components/layout/Panel";
import { t } from "../i18n";
import type { UploadProgress } from "./api";

const MB = 1024 * 1024;

const megabytes = (bytes: number) => (bytes / MB).toFixed(bytes < 10 * MB ? 1 : 0);

// How much of the study has reached the server. After the last byte the server still stores the
// study in Orthanc, which for a large study takes a while, so that step is named separately.
export default function UploadPanel({ progress }: { progress: UploadProgress | null }) {
  const fraction = progress && progress.total > 0 ? Math.min(progress.loaded / progress.total, 1) : 0;
  const percent = Math.floor(fraction * 100);
  const sent = progress !== null && fraction >= 1;

  return (
    <Panel title={t("studies.upload.title")} aux={progress ? `${percent}%` : undefined}>
      <div className="pad upload">
        <div
          className={sent ? "upload__bar upload__bar--server" : "upload__bar"}
          role="progressbar"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={percent}
          aria-label={t("studies.upload.title")}
        >
          <i style={{ width: `${percent}%` }} />
        </div>
        <p className="upload__note">
          {!progress
            ? t("studies.upload.preparing")
            : sent
              ? t("studies.upload.server")
              : t("studies.upload.sent", { loaded: megabytes(progress.loaded), total: megabytes(progress.total) })}
        </p>
      </div>
    </Panel>
  );
}
