import type { ReactNode } from "react";
import { Icon } from "@/components/ui/icon";

export type Tone = "" | "ok" | "warn" | "bad" | "ai";

export function Badge({ tone = "", icon, children }: { tone?: Tone; icon?: string; children: ReactNode }) {
  return (
    <span className={`badge ${tone}`}>
      {icon && <Icon name={icon} size="sm" />}
      {children}
    </span>
  );
}
