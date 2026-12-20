"use client";

import { LogOut } from "lucide-react";
import { useRouter } from "next/navigation";
import { useCallback, useState } from "react";
import { Button } from "@/components/ui/button";
import { useResource } from "@/hooks/useResource";
import type { Failure } from "@/lib/api";
import { sessions } from "@/lib/session";

export function SignOutButton({ onFailure }: { onFailure?: (failure: Failure) => void }) {
  const router = useRouter();
  const [failed, setFailed] = useState(false);

  async function signOut() {
    const result = await sessions.logout("recruiter");
    if (result.ok || result.status === 401) router.replace("/login");
    else if (onFailure) onFailure(result);
    else setFailed(true);
  }

  return (
    <Button size="sm" onClick={signOut}>
      <LogOut size={16} aria-hidden="true" />
      {failed ? "Sign out failed, retry" : "Sign out"}
    </Button>
  );
}

/** For public pages: the button appears only when a recruiter is signed in. */
export function SessionSignOut() {
  const load = useCallback((signal: AbortSignal) => sessions.get("recruiter", signal), []);
  const { state } = useResource(load);
  return state.status === "ready" && state.data.authenticated ? <SignOutButton /> : null;
}
