import type { ReactNode } from "react";

interface Props {
  title: string;
  summary?: string | null;
  state: string;
  open: boolean;
  onToggle: () => void;
  // beside the strip's title, e.g. the arrows between lesions
  aside?: ReactNode;
  children: ReactNode;
}

// one part of the form (the study, a lesion, the conclusion) under a strip that folds it
export default function FormPart({ title, summary, state, open, onToggle, aside, children }: Props) {
  return (
    <section className="part">
      <div className="part__head">
        <button type="button" className="part__toggle" aria-expanded={open} onClick={onToggle}>
          <span className={open ? "chevron chevron--open" : "chevron"} aria-hidden="true" />
          <span className="part__title">
            {title}
            {summary && <span className="part__summary">{summary}</span>}
          </span>
          <span className="part__state">{state}</span>
        </button>
        {aside}
      </div>
      {open && <div className="part__body">{children}</div>}
    </section>
  );
}
