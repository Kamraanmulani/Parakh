"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import type { Failure, Result } from "@/lib/api";
import { fetchReport, type Report } from "@/lib/report";

const MAX_FAILURES = 5;
/** Refusals after which nothing already on screen may stay there. */
const DENIED = new Set([401, 403, 404]);

interface State {
  report: Report | null;
  failure: Failure | null;
}

/** Loads the report and polls while it is pending, at the pace the server asks for. */
export function useReport(attemptId: string) {
  const [state, setState] = useState<State>({ report: null, failure: null });
  const [round, setRound] = useState(0);
  const abort = useRef<AbortController | null>(null);

  const apply = useCallback((result: Result<Report>) => {
    if (result.ok) return setState({ report: result.data, failure: null });
    const denied = DENIED.has(result.status ?? 0);
    setState((old) => ({ report: denied ? null : old.report, failure: result }));
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    abort.current = controller;
    let timer: ReturnType<typeof setTimeout> | undefined;
    let failures = 0;
    let wait = 0; // the server's last advised delay; 0 until it says "pending"

    async function load() {
      const result = await fetchReport(attemptId, controller.signal);
      if (controller.signal.aborted) return;
      if (result.ok) {
        failures = 0;
        apply(result);
        if (result.data.status !== "pending") return;
        wait = Math.max(result.data.retryAfterMs, 1000);
      } else {
        failures++;
        if (!wait || !result.retryable || failures >= MAX_FAILURES) return apply(result);
      }
      const delay = Math.min(wait * 2 ** failures, 30_000);
      timer = setTimeout(() => load().catch(() => {}), failures ? delay : wait);
    }

    load().catch(() => {}); // aborted
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [attemptId, round, apply]);

  const retry = useCallback(() => {
    setState({ report: null, failure: null });
    setRound((n) => n + 1);
  }, []);

  /** One fresh read that keeps the page as it is meanwhile. */
  const refresh = useCallback(async () => {
    const result = await fetchReport(attemptId, abort.current?.signal);
    apply(result);
    return result;
  }, [attemptId, apply]);

  return { ...state, retry, refresh };
}
