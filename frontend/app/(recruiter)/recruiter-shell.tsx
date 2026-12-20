"use client";

import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { NavLink, Shell } from "@/components/shell";
import { ErrorPanel, Loading, ResourceView } from "@/components/states";
import { Button } from "@/components/ui/button";
import { useResource } from "@/hooks/useResource";
import type { Failure } from "@/lib/api";
import { sessions } from "@/lib/session";

export default function RecruiterShell({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [error, setError] = useState<Failure | null>(null);

  // A page restored from the back/forward cache must not show a signed-out account's data.
  useEffect(() => {
    const restored = (event: PageTransitionEvent) => event.persisted && location.reload();
    window.addEventListener("pageshow", restored);
    return () => window.removeEventListener("pageshow", restored);
  }, []);

  async function signOut() {
    const result = await sessions.logout("recruiter");
    if (result.ok || result.status === 401) router.replace("/login");
    else setError(result);
  }

  return (
    <Shell
      nav={
        <>
          <NavLink href="/dashboard" current={pathname === "/dashboard"}>
            Dashboard
          </NavLink>
          <NavLink href="/architecture">Architecture</NavLink>
          <Button size="sm" onClick={signOut}>
            Sign out
          </Button>
        </>
      }
    >
      {error && <ErrorPanel failure={error} />}
      <Gate key={pathname}>{children}</Gate>
    </Shell>
  );
}

/** Usability only: every server operation enforces access itself. */
function Gate({ children }: { children: ReactNode }) {
  const router = useRouter();
  const load = useCallback((signal: AbortSignal) => sessions.get("recruiter", signal), []);
  const { state, retry } = useResource(load);
  const signedOut = state.status === "ready" && !state.data.authenticated;

  useEffect(() => {
    if (signedOut) router.replace("/login");
  }, [signedOut, router]);

  return (
    <ResourceView state={state} retry={retry}>
      {() => (signedOut ? <Loading label="Redirecting to sign in…" /> : children)}
    </ResourceView>
  );
}
