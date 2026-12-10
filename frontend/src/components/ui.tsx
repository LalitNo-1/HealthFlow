import type { ReactNode } from "react";
import { ApiError } from "../lib/api";

type Tone = "good" | "warning" | "serious" | "critical" | "neutral" | "info";
const ICON: Record<Tone, string> = { good: "✓", warning: "◷", serious: "!", critical: "⚠", neutral: "•", info: "→" };

/** Status badge: colour + icon + text, so state is never conveyed by colour alone. */
export function Badge({ tone, children, title }: { tone: Tone; children: ReactNode; title?: string }) {
  return (
    <span className={`badge badge-${tone}`} title={title}>
      <span aria-hidden="true" className="badge-icon">{ICON[tone]}</span>
      {children}
    </span>
  );
}

export function Card({ title, actions, children, className }: {
  title?: ReactNode; actions?: ReactNode; children: ReactNode; className?: string;
}) {
  return (
    <section className={`card ${className ?? ""}`}>
      {(title || actions) && (
        <header className="card-head">
          {title && <h2>{title}</h2>}
          {actions && <div className="card-actions">{actions}</div>}
        </header>
      )}
      {children}
    </section>
  );
}

export function PageHeader({ title, subtitle, actions }: { title: string; subtitle?: ReactNode; actions?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {subtitle && <p className="muted">{subtitle}</p>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  );
}

export function ErrorBox({ error, prefix = "Could not load" }: { error: unknown; prefix?: string }) {
  if (!error) return null;
  const msg = error instanceof ApiError ? `${error.status}: ${error.message}` : String(error);
  return <div role="alert" className="alert alert-critical">{prefix}: {msg}</div>;
}

export function Loading() {
  return <p className="muted" aria-live="polite">Loading…</p>;
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="empty">{children}</p>;
}

export function Mono({ children }: { children: ReactNode }) {
  return <code className="mono">{children}</code>;
}
