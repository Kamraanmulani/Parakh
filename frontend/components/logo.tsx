"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";

/** The प monogram: headline bar and stem that also read as a P, with a voice waveform inside. */
export function Logo() {
  const path = usePathname();
  const mark = (
    <>
      <svg width="34" height="34" viewBox="0 0 64 64" fill="none" strokeLinecap="round" aria-hidden="true">
        <g stroke="var(--ai)" strokeWidth="6">
          <path d="M6 11H58" />
          <path d="M48 12V56" strokeWidth="6.5" />
          <path d="M16 12V32Q16 44 28 44H48" />
        </g>
        <path d="M26 24V32M32 19V37M38 24V32" stroke="var(--you)" strokeWidth="4.5" />
      </svg>
      Parakh
    </>
  );
  // Candidates stay put: a stray click must not take them out of an interview.
  if (/^\/(join|interview)(\/|$)/.test(path)) return <span className="brand">{mark}</span>;
  return (
    <Link href="/" className="brand">
      {mark}
    </Link>
  );
}
