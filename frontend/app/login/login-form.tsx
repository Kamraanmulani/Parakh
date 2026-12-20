"use client";

import { useRouter } from "next/navigation";
import { useEffect, useRef, useState, type FormEvent } from "react";
import { ErrorPanel } from "@/components/states";
import { Banner } from "@/components/ui/banner";
import { Button } from "@/components/ui/button";
import { describe, Field } from "@/components/ui/field";
import { Icon } from "@/components/ui/icon";
import type { Failure } from "@/lib/api";
import { sessions } from "@/lib/session";

function LoginError({ failure }: { failure: Failure }) {
  if (failure.status === 401) {
    return (
      <Banner kind="bad" title="Login or password is incorrect">
        {failure.message}
      </Banner>
    );
  }
  if (failure.status === 429) {
    const minutes = failure.retryAfterMs && Math.ceil(failure.retryAfterMs / 60_000);
    return (
      <Banner kind="warn" icon="clock" role="alert" title="Too many attempts">
        {minutes ? `Sign in is paused. Try again in about ${minutes} min.` : failure.message}
      </Banner>
    );
  }
  return <ErrorPanel failure={failure} />;
}

export default function LoginForm({ expired }: { expired: boolean }) {
  const router = useRouter();
  const [error, setError] = useState<Failure | null>(null);
  const [missing, setMissing] = useState<{ login?: string; password?: string }>({});
  const [busy, setBusy] = useState(false);
  const [ready, setReady] = useState(false); // no native submit before hydration
  const [show, setShow] = useState(false);
  const form = useRef<HTMLFormElement>(null);

  useEffect(() => {
    const controller = new AbortController();
    sessions.get("recruiter", controller.signal).then(
      (result) => {
        if (controller.signal.aborted) return;
        if (result.ok && result.data.authenticated) router.replace("/dashboard");
        else setReady(true);
      },
      () => {},
    );
    return () => controller.abort();
  }, [router]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    const login = String(data.get("login"));
    const password = String(data.get("password"));
    const problems = {
      login: login.trim() ? undefined : "Enter your login.",
      password: password ? undefined : "Enter your password.",
    };
    setMissing(problems);
    setError(null);
    const first = problems.login ? "login" : problems.password ? "password" : null;
    if (first) return (form.current?.elements.namedItem(first) as HTMLInputElement).focus();
    setBusy(true);
    const result = await sessions.login(login, password);
    if (result.ok) return router.replace("/dashboard");
    setError(result);
    setBusy(false);
  }

  return (
    <>
      {error ? (
        <LoginError failure={error} />
      ) : (
        expired && (
          <Banner title="Your session expired">For safety you were signed out. Sign in again to continue.</Banner>
        )
      )}
      <form ref={form} method="post" noValidate onSubmit={submit} className="card f fc g4" aria-label="Sign in">
        <Field id="login" label="Login" error={missing.login}>
          <input
            {...describe("login", false, missing.login)}
            name="login"
            className="inp"
            autoComplete="username"
            maxLength={10000}
          />
        </Field>
        <Field id="password" label="Password" error={missing.password}>
          <div className="pw">
            <input
              {...describe("password", false, missing.password)}
              name="password"
              type={show ? "text" : "password"}
              className="inp"
              autoComplete="current-password"
            />
            <Button variant="quiet" aria-label="Show password" aria-pressed={show} onClick={() => setShow(!show)}>
              <Icon name={show ? "eye" : "eye-off"} size="sm" />
            </Button>
          </div>
        </Field>
        <Button type="submit" variant="primary" disabled={!ready || busy}>
          <Icon name={busy ? "loader" : "lock"} size="sm" />
          {busy ? "Signing in…" : "Sign in"}
        </Button>
      </form>
    </>
  );
}
