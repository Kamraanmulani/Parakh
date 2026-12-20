import { LayoutDashboard, Network,type LucideIcon } from "lucide-react";
import Link from "next/link";
import type { ReactNode } from "react";
import { Logo } from "./logo";

const WIDTHS = { wide: "page f fc g5", narrow: "page narrow f fc g5", full: "page f fc g6" };

/** Header and main landmark shared by every layout. */
export function Shell({
  tabs,
  actions,
  width = "wide",
  className = "",
  children,
}: {
  tabs?: ReactNode;
  actions?: ReactNode;
  width?: keyof typeof WIDTHS;
  /** A scope for page-family styles, such as "rec". */
  className?: string;
  children: ReactNode;
}) {
  return (
    <>
      <header className="hd">
        <Logo />
        {tabs && (
          <nav aria-label="Main" className="tabs">
            {tabs}
          </nav>
        )}
        {actions && <div className="hd-r">{actions}</div>}
      </header>
      <main id="main" tabIndex={-1} className={`${WIDTHS[width]} ${className}`}>
        {children}
      </main>
    </>
  );
}

export function NavLink({
  href,
  icon: Glyph,
  current,
  children,
}: {
  href: string;
  icon: LucideIcon;
  /** "page" for the page itself, "true" for a section that contains it. */
  current?: "page" | "true";
  children: ReactNode;
}) {
  return (
    <Link href={href} className="tab" aria-current={current}>
      <Glyph size={16} aria-hidden="true" />
      {children}
    </Link>
  );
}

/** The same two tabs on every page but the candidate's. Signed out, Dashboard leads to sign-in. */
export function MainTabs({ dashboard, architecture }: { dashboard?: "page" | "true"; architecture?: "page" }) {
  return (
    <>
      <NavLink href="/dashboard" icon={LayoutDashboard} current={dashboard}>
        Dashboard
      </NavLink>
      <NavLink href="/architecture" icon={Network} current={architecture}>
        Architecture
      </NavLink>
    </>
  );
}
