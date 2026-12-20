"use client";

import { useRef, useState } from "react";
import { ErrorPanel } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Icon } from "@/components/ui/icon";
import type { Failure } from "@/lib/api";
import { withdraw } from "@/lib/candidate";

/** Withdrawal always asks first, and reports success only after the server confirms it. */
export function WithdrawButton({
  attemptId,
  onConfirm,
  onUnconfirmed,
  onWithdrawn,
}: {
  attemptId: string;
  /** Runs as soon as the choice is confirmed, before the server answers. */
  onConfirm?: () => void;
  /** The server did not confirm: nothing may claim the interview was withdrawn. */
  onUnconfirmed?: () => void;
  onWithdrawn: () => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [key] = useState(() => crypto.randomUUID());
  const [busy, setBusy] = useState(false);
  const [failure, setFailure] = useState<Failure | null>(null);

  async function confirm() {
    onConfirm?.();
    setBusy(true);
    setFailure(null);
    const result = await withdraw(attemptId, key);
    setBusy(false);
    if (!result.ok) {
      onUnconfirmed?.();
      return setFailure(result);
    }
    dialog.current?.close();
    onWithdrawn();
  }

  return (
    <div className="foot-action">
      <Button variant="quietDanger" onClick={() => dialog.current?.showModal()}>
        <Icon name="withdraw" size="sm" />
        Withdraw and delete
      </Button>
      <dialog ref={dialog} className="dlg" aria-labelledby="withdraw-title">
        <h2 id="withdraw-title">Withdraw from this interview?</h2>
        <p>Your interview is hidden from reviewers at once and deleted. This cannot be undone.</p>
        {failure && (
          <>
            <p role="status">Withdrawal is not confirmed. Try again.</p>
            <ErrorPanel failure={failure} />
          </>
        )}
        <div className="f fw g3">
          <Button autoFocus onClick={() => dialog.current?.close()}>
            Keep my interview
          </Button>
          <Button variant="danger" disabled={busy} onClick={confirm}>
            {busy ? "Withdrawing…" : "Withdraw and delete"}
          </Button>
        </div>
      </dialog>
    </div>
  );
}
