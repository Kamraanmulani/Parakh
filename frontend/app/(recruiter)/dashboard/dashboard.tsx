"use client";

import Link from "next/link";
import { useCallback, useState } from "react";
import type { z } from "zod";
import { PagedList } from "@/components/paged-list";
import { Badge, type Tone } from "@/components/ui/badge";
import { Banner } from "@/components/ui/banner";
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
const REPORT_TONE: Record<NonNullable<Attempt["reportStatus"]>, Tone> = {
  ready: "ok",
  needs_review: "warn",
  failed: "bad",
  pending: "ai",
};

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

  return (
    <>
      <div className="f jb ac fw g3">
        <h1 className="h1">Dashboard</h1>
        <Link className={buttonVariants({ variant: "primary" })} href="/roles/new">
          <Icon name="plus" size="sm" />
          Create role
        </Link>
      </div>

      <section aria-labelledby="roles" className="f fc g2">
        <h2 id="roles" className="h2">
          Roles
        </h2>
        <PagedList
          load={roles}
          empty="No roles yet. Create a role first, then invite a candidate."
          itemKey={(role) => role.roleId}
          columns={
            <>
              <span style={{ flex: "2 1 200px" }}>Role</span>
              <span style={{ flex: "1 1 100px" }}>Minutes</span>
              <span style={{ flex: "1 1 100px" }}>Published</span>
              <span style={{ flex: "0 0 120px" }} />
            </>
          }
          render={(role) => (
            <>
              <span style={{ flex: "2 1 200px" }}>
                <b className="b">{role.title}</b>
              </span>
              <span style={{ flex: "1 1 100px" }}>{Math.round(role.budgetS / 60)} min</span>
              <span style={{ flex: "1 1 100px" }}>{day(role.createdAt)}</span>
              <span style={{ flex: "0 0 120px" }}>
                <Button size="sm" aria-label={`Open role ${role.title}`} onClick={() => setRoleId(role.roleId)}>
                  Open role
                </Button>
              </span>
            </>
          )}
        />
      </section>

      <section aria-labelledby="attempts" className="f fc g2">
        <div className="f jb ac fw g3">
          <h2 id="attempts" className="h2">
            Attempts
          </h2>
          <div className="f fw g3 ac">
            <label className="f ac g2 sm">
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
            <label className="f ac g2 sm">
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
          </div>
        </div>
        <PagedList
          key={`${roleFilter}:${status}:${reload}`}
          load={attempts}
          empty={roleFilter || status ? "No attempts match these filters." : "No attempts yet."}
          itemKey={(attempt) => attempt.attemptId}
          columns={
            <>
              <span style={{ flex: "2 1 180px" }}>Candidate</span>
              <span style={{ flex: "1 1 140px" }}>Attempt</span>
              <span style={{ flex: "1 1 130px" }}>Report</span>
              <span style={{ flex: "1 1 110px" }}>Decision</span>
              <span style={{ flex: "0 0 96px" }} />
            </>
          }
          render={(attempt) => {
            const [tone, icon, label] = STATUS[attempt.status];
            return (
              <>
                <span style={{ flex: "2 1 180px" }}>
                  <b className="b">{attempt.candidateAlias ?? "Unnamed candidate"}</b>
                  <br />
                  <span className="sm muted">
                    {attempt.title}
                    {attempt.startedAt && ` · ${day(attempt.startedAt)}`}
                  </span>
                </span>
                <span style={{ flex: "1 1 140px" }}>
                  <Badge tone={tone} icon={icon}>
                    {label}
                  </Badge>
                </span>
                <span style={{ flex: "1 1 130px" }}>
                  <Badge tone={attempt.reportStatus ? REPORT_TONE[attempt.reportStatus] : ""}>
                    {attempt.reportStatus ? `Report ${attempt.reportStatus.replace("_", " ")}` : "No report"}
                  </Badge>
                </span>
                <span className="sm" style={{ flex: "1 1 110px" }}>
                  Decision: {attempt.decision ?? "none"}
                </span>
                <span style={{ flex: "0 0 96px" }}>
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
      </section>

      <section aria-labelledby="quality" className="f fc g2">
        <h2 id="quality" className="h2">
          Interview quality
        </h2>
        <Banner title="Metrics are not available yet">
          Timing and quality figures appear once the server reports them.
        </Banner>
      </section>

      {roleId && <RoleDrawer key={roleId} roleId={roleId} onClose={close} />}
    </>
  );
}
