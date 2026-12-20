"use client";

import { usePathname, useRouter } from "next/navigation";
import { useCallback, useEffect, useState, type ReactNode } from "react";
import { MainTabs, Shell } from "@/components/shell";
import { SignOutButton } from "@/components/sign-out";
import { ErrorPanel, Loading, ResourceView } from "@/components/states";
import { useResource } from "@/hooks/useResource";
import type { Failure } from "@/lib/api";
import { sessions } from "@/lib/session";

export default function RecruiterShell({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [error, setError] = useState<Failure | null>(null);

  // A page restored from the back/forward cache must not show a signed-out account's data.
  useEffect(() => {
    const restored = (event: PageTransitionEvent) => event.persisted && location.reload();
    window.addEventListener("pageshow", restored);
    return () => window.removeEventListener("pageshow", restored);
  }, []);

  return (
    <Shell
      className="rec"
      tabs={<MainTabs dashboard={pathname === "/dashboard" ? "page" : "true"} />}
      actions={<SignOutButton onFailure={setError} />}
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
