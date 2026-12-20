"use client";

import { useCallback, type ReactNode } from "react";
import type { z } from "zod";
import { Notice, ResourceView } from "@/components/states";
import { useResource } from "@/hooks/useResource";
import { api, call, failure, type Result } from "@/lib/api";
import { responses, type CandidateSnapshot } from "@/lib/schemas/http";
import { sessions } from "@/lib/session";

type Snapshot = z.infer<typeof CandidateSnapshot>;

/** Loads the snapshot only for the attempt this browser's candidate session is bound to. */
export function CandidateAttempt({
  id,
  heading,
  children,
}: {
  id: string;
  /** Page heading while there is no snapshot to title the page from. */
  heading?: string;
  children: (s: Snapshot) => ReactNode;
}) {
  const load = useCallback(
    async (signal: AbortSignal): Promise<Result<Snapshot | null>> => {
      const session = await sessions.get("candidate", signal);
      if (!session.ok) return session;
      if (!session.data.authenticated) return { ok: true, data: null };
      if (session.data.attemptId !== id) {
        return failure("api", "NOT_FOUND", "This interview is not available in this browser.", { status: 404 });
      }
      return call(responses.getCandidateSnapshot, () =>
        api.GET("/api/v1/attempts/{id}", { params: { path: { id } }, signal }),
      );
    },
    [id],
  );
  const { state, retry } = useResource(load);
  const title = heading && !(state.status === "ready" && state.data) && <h1 className="h1 center">{heading}</h1>;
  return (
    <>
      {title}
    <ResourceView state={state} retry={retry}>
      {(snapshot) =>
        snapshot ? (
          children(snapshot)
        ) : (
          <Notice title="Open your invitation link">This browser has no active interview session.</Notice>
        )
      }
    </ResourceView>
    </>
  );
}
