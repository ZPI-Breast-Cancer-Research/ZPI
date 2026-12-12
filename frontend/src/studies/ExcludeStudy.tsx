import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type FormEvent } from "react";

import { errorText } from "../api";
import { useToast } from "../components/Toast";
import { t } from "../i18n";
import { queryKeys } from "../queryKeys";
import { excludeStudy, type StudyRow } from "./api";

// Takes a study out of training for good; the backend wants the reason, for the event log.
export default function ExcludeStudy({ study }: { study: StudyRow }) {
  const toast = useToast();
  const queryClient = useQueryClient();
  const [asking, setAsking] = useState(false);
  const [reason, setReason] = useState("");
  const exclude = useMutation({
    mutationFn: (text: string) => excludeStudy(study.id, text),
    onSuccess: () => {
      toast(t("studies.exclude.done", { number: study.number ?? "—" }));
      setAsking(false);
      setReason("");
    },
    onError: (error) => toast(t("studies.exclude.failed", { why: errorText(error) })),
    // after a refusal too: someone else may have excluded it meanwhile
    onSettled: () => {
      queryClient.invalidateQueries({ queryKey: queryKeys.studies });
      // the corrections waiting for the next training change with it
      queryClient.invalidateQueries({ queryKey: queryKeys.models });
    },
  });

  if (study.trainingExcluded) return <p className="note">{t("studies.exclude.already")}</p>;
  if (!asking) {
    return (
      <button type="button" className="btn btn--small" onClick={() => setAsking(true)}>
        {t("studies.action.exclude")}
      </button>
    );
  }

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (reason.trim() && !exclude.isPending) exclude.mutate(reason.trim());
  };
  return (
    <form className="exclude" onSubmit={submit}>
      <label htmlFor="exclude-reason">{t("studies.exclude.reason")}</label>
      <input id="exclude-reason" className="input" value={reason} onChange={(event) => setReason(event.target.value)} autoFocus />
      <p className="field__help">{t("studies.exclude.help")}</p>
      <div className="exclude__actions">
        <button type="button" className="btn btn--small" onClick={() => setAsking(false)}>
          {t("studies.exclude.cancel")}
        </button>
        <button type="submit" className="btn btn--small btn--primary" disabled={!reason.trim() || exclude.isPending}>
          {t("studies.action.exclude")}
        </button>
      </div>
    </form>
  );
}
