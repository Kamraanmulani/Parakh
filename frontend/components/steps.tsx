import type { ReactNode } from "react";
import { Icon } from "@/components/ui/icon";

const STEPS = ["Notice", "Device check", "Interview", "Receipt"];

/** Where the candidate is. Decorative order only: it offers no navigation. */
export function Steps({ current }: { current: 1 | 2 | 3 | 4 }) {
  return (
    <ol className="steps" aria-label="Your progress">
      {STEPS.map((name, i) => (
        <li
          key={name}
          className={i + 1 === current ? "step on" : i + 1 < current ? "step done" : "step"}
          aria-current={i + 1 === current ? "step" : undefined}
        >
          <b>{i + 1}</b>
          <span>{name}</span>
        </li>
      ))}
    </ol>
  );
}

/** Centred heading for the pages that say one thing. */
export function Hero({
  icon,
  tone = "",
  title,
  children,
}: {
  icon: string;
  tone?: "" | "ok" | "warn" | "muted";
  title: string;
  children?: ReactNode;
}) {
  return (
    <div className="hero">
      <span className={`medal ${tone}`}>
        <Icon name={icon} size="lg" />
      </span>
      <h1 className="h1">{title}</h1>
      {children}
    </div>
  );
}
