"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { Banner } from "@/components/ui/banner";
import { Button } from "@/components/ui/button";
import type { Failure } from "@/lib/api";
import type { Resource } from "@/hooks/useResource";

export function Loading({ label = "Loading…" }: { label?: string }) {
  return (
    <div className="f fc g3" role="status" aria-busy="true">
      <span className="muted sm">{label}</span>
      <div className="skel" style={{ width: "70%" }} />
      <div className="skel" />
    </div>
  );
}

export function Notice({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <Banner title={title} role="status">
      {children}
    </Banner>
  );
}

function title(failure: Failure): string {
  if (failure.status === 401) return "Your session has ended";
  if (failure.code === "NOT_IMPLEMENTED") return "Not available yet";
  if (failure.status === 403 || failure.status === 404) return "Not available";
  if (failure.kind === "network") return "Cannot reach the service";
  if (failure.kind === "invalid") return "Unexpected response";
  return "That did not work";
}

export function ErrorPanel({ failure, onRetry }: { failure: Failure; onRetry?: () => void }) {
  return (
    <Banner
      kind="bad"
      role="alert"
      title={title(failure)}
      action={
        onRetry &&
        failure.retryable && (
          <Button size="sm" onClick={onRetry}>
            Try again
          </Button>
        )
      }
    >
      {failure.message}
      {failure.requestId && <div className="xs">Request ID: {failure.requestId}</div>}
      {failure.status === 401 && failure.code === "SESSION_EXPIRED" && (
        <div>
          <Link href="/login?expired=1" className="lnk">
            Sign in
          </Link>
        </div>
      )}
    </Banner>
  );
}

export function ResourceView<T>({
  state,
  retry,
  children,
}: {
  state: Resource<T>;
  retry: () => void;
  children: (data: T) => ReactNode;
}) {
  if (state.status === "loading") return <Loading />;
  if (state.status === "error") return <ErrorPanel failure={state.failure} onRetry={retry} />;
  return <>{children(state.data)}</>;
}
