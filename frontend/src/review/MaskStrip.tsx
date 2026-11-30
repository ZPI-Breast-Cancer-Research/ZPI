import Hint from "../components/Hint";
import { t } from "../i18n";
import Icon from "../viewer/icons";
import type { MaskFailure, MaskState } from "./api";

interface Props {
  corrected: boolean;
  // approved on its own: locked until the approval is taken back
  approved: boolean;
  // what there is to approve; a null mask alone may still be running, failed or not loaded
  state: MaskState;
  failure?: MaskFailure | null;
  // slices that differ from the model's mask in the main view
  edited: number;
  // empty slices between drawn ones, numbered from 0
  gaps: number[];
  version?: string;
  pending: boolean;
  onGoTo: (index: number) => void;
  onFill: () => void;
  onRestore: () => void;
  onApprove: () => void;
  onUnapprove: () => void;
  showMask: boolean;
  onToggleMask: () => void;
  showFrame: boolean;
  onToggleFrame: () => void;
}

// only what is about the mask itself: its state, a gap to fill, the way back to the model's, approving it
export default function MaskStrip(props: Props) {
  const {
    corrected,
    approved,
    state,
    failure,
    edited,
    gaps,
    version,
    pending,
    onGoTo,
    onFill,
    onRestore,
    onApprove,
    onUnapprove,
    showMask,
    onToggleMask,
    showFrame,
    onToggleFrame,
  } = props;
  // nothing to approve yet: the model is still running, failed, or its mask did not load
  const blocked = !approved && (state === "processing" || state === "failed" || state === "unavailable");
  // the doctor confirms there is nothing to mark, unless they drew something the model missed
  const confirmsEmpty = state === "empty" && !corrected;
  const label = approved
    ? t("review.mask.approved")
    : corrected
      ? t("review.mask.corrected")
      : state === "failed"
        ? t("review.mask.failed", { reason: t(`review.mask.failure.${failure ?? "other"}`) })
        : state === "processing" || state === "unavailable" || state === "empty"
          ? t(`review.mask.${state}`)
          : t("review.mask.proposed");
  return (
    <div className="mask-strip" aria-label={t("review.mask")}>
      <MaskToggle shown={showMask} onToggle={onToggleMask} />
      <button type="button" className="mask-strip__eye" aria-pressed={showFrame} title={t("viewer.frameShown")} onClick={onToggleFrame}>
        <Icon name="frame" />
        {!showFrame && t("viewer.maskHidden")}
        <kbd>O</kbd>
      </button>
      <span
        className={blocked ? "mask-strip__state mask-strip__state--blocked" : corrected && !approved ? "mask-strip__state mask-strip__state--corrected" : "mask-strip__state"}
        title={version && t("review.maskVersion", { v: version })}
      >
        {label}
        {corrected && edited > 0 && <small> {t(edited === 1 ? "review.mask.onSlice" : "review.mask.onSlices", { n: edited })}</small>}
      </span>
      {!approved && gaps.length > 0 && (
        <span className="mask-strip__gap">
          {t(gaps.length === 1 ? "review.mask.gap" : "review.mask.gaps", { n: gaps.length })}{" "}
          <button type="button" className="link" onClick={() => onGoTo(gaps[0])}>
            {gaps[0] + 1}
          </button>
          {" · "}
          <Hint name={t("viewer.fill")} shortcut="I" text={t("viewer.hint.fill")} place="top">
            <button type="button" className="link" onClick={onFill}>
              {t(gaps.length === 1 ? "review.mask.fillGap" : "review.mask.fillGaps")}
            </button>
          </Hint>
        </span>
      )}
      <span className="mask-strip__end">
        {approved ? (
          <button type="button" className="btn" disabled={pending} onClick={onUnapprove}>
            {t("review.mask.unapprove")}
          </button>
        ) : (
          <>
            {corrected && (
              <button type="button" className="link" onClick={onRestore}>
                {t("review.mask.restore")}
              </button>
            )}
            <button
              type="button"
              className="btn btn--confirm"
              disabled={pending || blocked}
              title={t(confirmsEmpty ? "review.mask.approveEmptyTitle" : "review.mask.approveTitle")}
              onClick={onApprove}
            >
              {t(confirmsEmpty ? "review.mask.approveEmpty" : "review.mask.approve")}
            </button>
          </>
        )}
      </span>
    </div>
  );
}

export function MaskToggle({ shown, onToggle }: { shown: boolean; onToggle: () => void }) {
  return (
    <button type="button" className="mask-strip__eye" aria-pressed={shown} title={t("viewer.maskShown")} onClick={onToggle}>
      <Icon name="eye" />
      {!shown && t("viewer.maskHidden")}
      <kbd>M</kbd>
    </button>
  );
}
