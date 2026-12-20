import Link from "next/link";
import type { ReactNode } from "react";
import { Icon } from "@/components/ui/icon";

/** Title block shared by the recruiter pages: an optional way back, one line, one action. */
export function PageHeader({
  title,
  subtitle,
  back,
  children,
}: {
  title: string;
  subtitle?: string;
  back?: boolean;
  children?: ReactNode;
}) {
  return (
    <header className="phead">
      <div>
        {back && (
          <Link className="back" href="/dashboard">
            <Icon name="arrow-l" size="sm" />
            Dashboard
          </Link>
        )}
        <h1 className="h1">{title}</h1>
        {subtitle && <p className="tagline">{subtitle}</p>}
      </div>
      {children}
    </header>
  );
}
