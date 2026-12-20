import Link from "next/link";
import type { ReactNode } from "react";

const WIDTHS = { wide: "page f fc g5", narrow: "page narrow f fc g5", full: "page f fc g6" };

/** Header and main landmark shared by every layout. */
export function Shell({
  nav,
  width = "wide",
  children,
}: {
  nav: ReactNode;
  width?: keyof typeof WIDTHS;
  children: ReactNode;
}) {
  return (
    <>
      <header className="hd fw">
        <span className="brand">Parakh</span>
        <nav aria-label="Main" className="nav sm">
          {nav}
        </nav>
      </header>
      <main id="main" tabIndex={-1} className={WIDTHS[width]}>
        {children}
      </main>
    </>
  );
}

export function NavLink({ href, current, children }: { href: string; current?: boolean; children: ReactNode }) {
  return (
    <Link href={href} className="lnk" aria-current={current ? "page" : undefined}>
      {children}
    </Link>
  );
}
