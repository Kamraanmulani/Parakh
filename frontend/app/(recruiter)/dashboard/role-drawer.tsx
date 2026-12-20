"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { PagedList } from "@/components/paged-list";
import { ErrorPanel, ResourceView } from "@/components/states";
import { Badge, type Tone } from "@/components/ui/badge";
import { Banner } from "@/components/ui/banner";
import { Button, buttonVariants } from "@/components/ui/button";
import { describe, Field } from "@/components/ui/field";
import { Icon } from "@/components/ui/icon";
import { useResource } from "@/hooks/useResource";
import { api, call, type Failure } from "@/lib/api";
import { createOperation } from "@/lib/idempotency";
import { createInvitation, revokeInvitation, type InvitationBody } from "@/lib/recruiter";
import { responses } from "@/lib/schemas/http";

const TONE: Record<string, Tone> = { active: "ai", redeemed: "ok", revoked: "bad", expired: "" };
const when = (iso: string) => new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });

export default function RoleDrawer({ roleId, onClose }: { roleId: string; onClose: () => void }) {
  const dialog = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    if (!dialog.current?.open) dialog.current?.showModal();
  }, []);

  const load = useCallback(
    (signal: AbortSignal) =>
      call(responses.getRole, () => api.GET("/api/v1/roles/{id}", { params: { path: { id: roleId } }, signal })),
    [roleId],
  );
  const { state, retry } = useResource(load);
  const [revision, setRevision] = useState(0);

  return (
    <dialog ref={dialog} className="drawer-d" aria-labelledby="drawer-title" onClose={onClose}>
      <div className="dpanel">
        <div className="drawer-head">
          <div>
            <div className="eyebrow">Role · read only</div>
            <h2 id="drawer-title" className="h2">
              {state.status === "ready" ? state.data.title : "Role"}
            </h2>
            {state.status === "ready" && (
              <p className="sm muted">
                {state.data.level} · {Math.round(state.data.budgetS / 60)} minutes · English (India)
              </p>
            )}
          </div>
          <Button size="sm" aria-label="Close role details" onClick={() => dialog.current?.close()}>
            <Icon name="x" size="sm" />
            Close
          </Button>
        </div>
        <div className="drawer-body">
          <ResourceView state={state} retry={retry}>
            {(role) => (
              <>
                <section className="f fc g2" aria-labelledby="skills-h">
                  <div className="f jb ac fw g2">
                    <h3 id="skills-h" className="h3">
                      Skills and weights
                    </h3>
                    <Link className={buttonVariants({ size: "sm" })} href={`/roles/new?copy=${roleId}`}>
                      <Icon name="copy" size="sm" />
                      Copy to new role
                    </Link>
                  </div>
                  <div>
                    {role.criteria.map((criterion) => (
                      <div className="kv" key={criterion.criterionId}>
                        <span>{criterion.name}</span>
                        <span>{criterion.weightBp / 100}%</span>
                      </div>
                    ))}
                  </div>
                  <p className="hint">Published roles cannot be edited. Copy it to change anything.</p>
                </section>
                <Invite roleId={roleId} onCreated={() => setRevision((n) => n + 1)} />
                <Invitations key={revision} roleId={roleId} />
              </>
            )}
          </ResourceView>
        </div>
      </div>
    </dialog>
  );
}

function Invite({ roleId, onCreated }: { roleId: string; onCreated: () => void }) {
  const [alias, setAlias] = useState("");
  const [hours, setHours] = useState(24);
  const [busy, setBusy] = useState(false);
  const [created, setCreated] = useState<{ shareUrl: string | null } | null>(null);
  const [copied, setCopied] = useState<"yes" | "failed" | null>(null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [operation] = useState(() => createOperation<InvitationBody>());
  const link = useRef<HTMLDivElement>(null);

  async function submit(event?: FormEvent) {
    event?.preventDefault();
    setBusy(true);
    setFailure(null);
    setCreated(null);
    setCopied(null);
    const candidateAlias = alias.trim() || null;
    const result = await operation.run(
      JSON.stringify([candidateAlias, hours]),
      // The server's own default covers 24 hours, so a fast browser clock cannot exceed it.
      () => ({
        candidateAlias,
        expiresAt: hours === 24 ? null : new Date(Date.now() + hours * 3_600_000).toISOString(),
      }),
      (body, key) => createInvitation(roleId, body, key),
    );
    if (!result) return;
    setBusy(false);
    if (!result.ok) return setFailure(result);
    setCreated(result.data);
    onCreated();
  }

  async function copy(url: string) {
    try {
      await navigator.clipboard.writeText(url);
      setCopied("yes");
    } catch {
      setCopied("failed");
      // Select the link so it can be copied by hand.
      if (link.current) window.getSelection()?.selectAllChildren(link.current);
    }
  }

  const aliasError = failure?.fields.find((f) => f.path === "body.candidateAlias")?.message;
  const expiryError = failure?.fields.find((f) => f.path === "body.expiresAt")?.message;
  const url = created?.shareUrl;

  return (
    <section className="f fc g3" aria-labelledby="invite-h">
      <h3 id="invite-h" className="h3">
        Create an invitation
      </h3>
      <form className="f fc g3" onSubmit={submit}>
        <Field id="alias" label="Candidate name (optional)" hint="For your own reference." error={aliasError}>
          <input
            {...describe("alias", true, aliasError)}
            className="inp"
            maxLength={200}
            value={alias}
            onChange={(e) => setAlias(e.target.value)}
          />
        </Field>
        <Field id="expiry" label="Expires after" hint="A link works once and lasts at most 24 hours." error={expiryError}>
          <select
            {...describe("expiry", true, expiryError)}
            className="inp"
            value={hours}
            onChange={(e) => setHours(Number(e.target.value))}
          >
            <option value={1}>1 hour</option>
            <option value={4}>4 hours</option>
            <option value={24}>24 hours (maximum)</option>
          </select>
        </Field>
        <Button type="submit" variant="primary" disabled={busy}>
          {busy ? "Creating…" : "Create invitation"}
        </Button>
      </form>
      {failure && !aliasError && !expiryError && <ErrorPanel failure={failure} onRetry={() => submit()} />}
      {url && (
        <div className="f fc g2">
          <Banner kind="warn" role="status" title="Copy this link now">
            It is shown once and cannot be shown again.
          </Banner>
          <div className="linkrow">
            <div className="linkbox" ref={link} data-testid="share-url">
              {url}
            </div>
            <div>
              <Button size="sm" onClick={() => copy(url)}>
                <Icon name={copied === "yes" ? "check" : "copy"} size="sm" />
                {copied === "yes" ? "Copied" : "Copy link"}
              </Button>
              <Button size="sm" variant="quiet" onClick={() => setCreated(null)}>
                Hide link
              </Button>
            </div>
          </div>
          {copied === "failed" && (
            <Banner kind="bad" title="Copy failed">
              Your browser blocked copying. The link is selected; copy it yourself.
            </Banner>
          )}
        </div>
      )}
      {created && !url && (
        <Banner title="No link is shown this time">
          This request was already made, and its link is only shown once. If you do not have the link, revoke that
          invitation below and create a new one.
        </Banner>
      )}
    </section>
  );
}

function Invitations({ roleId }: { roleId: string }) {
  const load = useCallback(
    (cursor: string | undefined, signal?: AbortSignal) =>
      call(responses.listInvitations, () =>
        api.GET("/api/v1/roles/{id}/invitations", { params: { path: { id: roleId }, query: { cursor } }, signal }),
      ),
    [roleId],
  );
  const [revoked, setRevoked] = useState<string[]>([]);
  const [failure, setFailure] = useState<Failure | null>(null);

  async function revoke(id: string) {
    setFailure(null);
    const result = await revokeInvitation(id);
    if (result.ok) setRevoked((old) => [...old, id]);
    else setFailure(result);
  }

  return (
    <section className="f fc g2" aria-labelledby="invitations-h">
      <h3 id="invitations-h" className="h3">
        Invitations
      </h3>
      {failure && <ErrorPanel failure={failure} />}
      <PagedList
        load={load}
        empty={<div className="empty">No invitations yet.</div>}
        itemKey={(item) => item.invitationId}
        render={(item) => {
          const status = revoked.includes(item.invitationId) ? "revoked" : item.status;
          const name = item.candidateAlias ?? "No name";
          return (
            <>
              <span className="grow">
                {name}
                <br />
                <span className="xs muted">Expires {when(item.expiresAt)}</span>
              </span>
              <Badge tone={TONE[status]}>{status}</Badge>
              {status === "active" && (
                <Button
                  size="sm"
                  variant="quietDanger"
                  aria-label={`Revoke invitation for ${name}`}
                  onClick={() => revoke(item.invitationId)}
                >
                  Revoke
                </Button>
              )}
            </>
          );
        }}
      />
      <p className="hint">Only unused links can be revoked.</p>
    </section>
  );
}
