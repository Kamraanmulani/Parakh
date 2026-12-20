"use client";

import Link from "next/link";
import { useCallback, useState } from "react";
import type { z } from "zod";
import { PageHeader } from "@/components/page-header";
import { PagedList } from "@/components/paged-list";
import { Badge, type Tone } from "@/components/ui/badge";
import { Button, buttonVariants } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import { api, call } from "@/lib/api";
import { responses, type AttemptSummary } from "@/lib/schemas/http";
import RoleDrawer from "./role-drawer";

type Attempt = z.infer<typeof AttemptSummary>;

const STATUS: Record<Attempt["status"], [Tone, string, string]> = {
  awaiting_consent: ["", "clock", "Awaiting consent"],
  setup: ["ai", "mic", "Setup"],
  live: ["ai", "volume", "Live"],
  completed: ["ok", "check-circle", "Completed"],
  declined: ["", "ban", "Declined"],
  withdrawn: ["", "eye-off", "Withdrawn"],
};
const REPORT: Record<NonNullable<Attempt["reportStatus"]>, [Tone, string]> = {
  ready: ["ok", "Ready"],
  needs_review: ["warn", "Needs review"],
  failed: ["bad", "Failed"],
  pending: ["ai", "Evaluating"],
};
const DECISION: Record<NonNullable<Attempt["decision"]>, string> = {
  advance: "Advance",
  reject: "Reject",
  rescreen: "Another screen",
};

const initials = (name: string | null) =>
  (name ?? "?")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((part) => Array.from(part)[0])
    .join("")
    .toUpperCase();

const day = (iso: string) => new Date(iso).toLocaleDateString("en-IN", { day: "numeric", month: "short" });

export default function Dashboard({ openRole }: { openRole: string | null }) {
  const [roleId, setRoleId] = useState(openRole);
  const [roleFilter, setRoleFilter] = useState("");
  const [status, setStatus] = useState<Attempt["status"] | "">("");
  const [roleNames, setRoleNames] = useState<Record<string, string>>({});
  const [reload, setReload] = useState(0); // attempts change when a drawer closes

  const roles = useCallback(async (cursor: string | undefined, signal?: AbortSignal) => {
    const result = await call(responses.listRoles, () =>
      api.GET("/api/v1/roles", { params: { query: { cursor } }, signal }),
    );
    if (result.ok) {
      const found = Object.fromEntries(result.data.items.map((r) => [r.roleId, r.title]));
      setRoleNames((old) => ({ ...old, ...found }));
    }
    return result;
  }, []);

  const attempts = useCallback(
    (cursor: string | undefined, signal?: AbortSignal) =>
      call(responses.listAttempts, () =>
        api.GET("/api/v1/attempts", {
          params: { query: { cursor, roleId: roleFilter || undefined, status: status || undefined } },
          signal,
        }),
      ),
    [roleFilter, status],
  );

  function close() {
    setRoleId(null);
    setReload((n) => n + 1);
    window.history.replaceState(null, "", "/dashboard");
  }

  const filtered = Boolean(roleFilter || status);
  const report = (attempt: Attempt) => (attempt.reportStatus ? REPORT[attempt.reportStatus] : null);

  return (
    <>
      <PageHeader title="Dashboard" subtitle="Publish a role, invite a candidate, review the evidence.">
        <Link className={buttonVariants({ variant: "primary" })} href="/roles/new">
          <Icon name="plus" size="sm" />
          Create role
        </Link>
      </PageHeader>

      <section aria-labelledby="roles" className="f fc g3">
        <h2 id="roles" className="h2">
          Roles
        </h2>
        <div className="panel g-roles">
          <PagedList
            load={roles}
            empty={
              <div className="empty">
                <Icon name="file" />
                <span>No roles yet. Create a role first, then invite a candidate.</span>
              </div>
            }
            itemKey={(role) => role.roleId}
            columns={
              <>
                <span>Role</span>
                <span>Length</span>
                <span>Published</span>
                <span />
              </>
            }
            render={(role) => (
              <>
                <span>
                  <b className="b">{role.title}</b>
                </span>
                <span className="quiet">{Math.round(role.budgetS / 60)} min</span>
                <span className="quiet">
                  <span className="col">Published </span>
                  {day(role.createdAt)}
                </span>
                <span className="end">
                  <Button size="sm" aria-label={`Open role ${role.title}`} onClick={() => setRoleId(role.roleId)}>
                    Open role
                  </Button>
                </span>
              </>
            )}
          />
        </div>
      </section>

      <section aria-labelledby="attempts" className="f fc g3">
        <h2 id="attempts" className="h2">
          Attempts
        </h2>
        <div className="panel g-attempts">
          <div className="toolbar">
            <label>
              Role{" "}
              <select className="sel" value={roleFilter} onChange={(e) => setRoleFilter(e.target.value)}>
                <option value="">All roles</option>
                {Object.entries(roleNames).map(([id, title]) => (
                  <option key={id} value={id}>
                    {title}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Status{" "}
              <select
                className="sel"
                value={status}
                onChange={(e) => setStatus(e.target.value as Attempt["status"] | "")}
              >
                <option value="">All statuses</option>
                {Object.entries(STATUS).map(([value, [, , label]]) => (
                  <option key={value} value={value}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            {filtered && (
              <Button
                size="sm"
                variant="quiet"
                onClick={() => {
                  setRoleFilter("");
                  setStatus("");
                }}
              >
                Clear filters
              </Button>
            )}
          </div>
          <PagedList
            key={`${roleFilter}:${status}:${reload}`}
            load={attempts}
            empty={
              <div className="empty">
                <Icon name={filtered ? "filter" : "user"} />
                <span>{filtered ? "No attempts match these filters." : "No attempts yet."}</span>
              </div>
            }
            itemKey={(attempt) => attempt.attemptId}
            columns={
              <>
                <span>Candidate</span>
                <span>Attempt</span>
                <span>Report</span>
                <span>Decision</span>
                <span />
              </>
            }
            render={(attempt) => {
              const [tone, icon, label] = STATUS[attempt.status];
              return (
                <>
                  <span className="who">
                    <span className="avatar" aria-hidden="true">
                      {initials(attempt.candidateAlias)}
                    </span>
                    <span>
                      <b className="b">{attempt.candidateAlias ?? "Unnamed candidate"}</b>
                      <br />
                      <span className="sm muted">
                        {attempt.title}
                        {attempt.startedAt && ` · ${day(attempt.startedAt)}`}
                      </span>
                    </span>
                  </span>
                  <span>
                    <span className="col">Attempt: </span>
                    <Badge tone={tone} icon={icon}>
                      {label}
                    </Badge>
                  </span>
                  <span>
                    <span className="col">Report: </span>
                    <Badge tone={report(attempt)?.[0]}>{report(attempt)?.[1] ?? "No report"}</Badge>
                  </span>
                  <span className="quiet">
                    <span className="col">Decision: </span>
                    {attempt.decision ? (
                      DECISION[attempt.decision]
                    ) : (
                      <>
                        <span aria-hidden="true">—</span>
                        <span className="sr">none</span>
                      </>
                    )}
                  </span>
                  <span className="end">
                    {attempt.reportStatus && (
                      <Link href={`/reports/${attempt.attemptId}`} className={buttonVariants({ size: "sm" })}>
                        Review
                      </Link>
                    )}
                  </span>
                </>
              );
            }}
          />
        </div>
      </section>

      <section aria-labelledby="quality" className="f fc g2">
        <h2 id="quality" className="h2">
          Interview quality
        </h2>
        <p className="note">
          <Icon name="info" size="sm" />
          Metrics are not available yet. Timing and quality figures appear once the server reports them.
        </p>
      </section>

      {roleId && <RoleDrawer key={roleId} roleId={roleId} onClose={close} />}
    </>
  );
}
