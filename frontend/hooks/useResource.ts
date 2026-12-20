"use client";

import { useCallback, useEffect, useState } from "react";
import type { Failure, Result } from "@/lib/api";

export type Resource<T> =
  | { status: "loading" }
  | { status: "error"; failure: Failure }
  | { status: "ready"; data: T };

/** `load` must be stable (useCallback). Unmounting aborts the request and drops the data. */
export function useResource<T>(load: (signal: AbortSignal) => Promise<Result<T>>) {
  const [state, setState] = useState<Resource<T>>({ status: "loading" });
  const [attempt, setAttempt] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal).then(
      (result) => {
        if (controller.signal.aborted) return;
        setState(result.ok ? { status: "ready", data: result.data } : { status: "error", failure: result });
      },
      () => {}, // aborted
    );
    return () => controller.abort();
  }, [load, attempt]);

  const retry = useCallback(() => {
    setState({ status: "loading" });
    setAttempt((n) => n + 1);
  }, []);

  return { state, retry };
}
