import type { ReactNode } from "react";
import { Icon } from "@/components/ui/icon";

const ICONS = { info: "info", warn: "alert", bad: "alert", ok: "check-circle" } as const;

export function Banner({
  kind = "info",
  title,
  icon,
  role = kind === "bad" ? "alert" : "status",
  children,
  action,
}: {
  kind?: keyof typeof ICONS;
  title: string;
  icon?: string;
  role?: "alert" | "status" | "note";
  children?: ReactNode;
  action?: ReactNode;
}) {
  return (
    <div className={`bn bn-${kind}`} role={role}>
      <Icon name={icon ?? ICONS[kind]} />
      <div className="grow">
        <b>{title}</b>
        {children}
      </div>
      {action}
    </div>
  );
}
