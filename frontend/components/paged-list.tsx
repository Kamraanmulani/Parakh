"use client";

import { useCallback, useState, type ReactNode } from "react";
import { ErrorPanel, ResourceView } from "@/components/states";
import { Button } from "@/components/ui/button";
import { useResource } from "@/hooks/useResource";
import type { Failure, Result } from "@/lib/api";

interface Page<T> {
  items: T[];
  nextCursor: string | null;
}

interface Props<T> {
  load: (cursor: string | undefined, signal?: AbortSignal) => Promise<Result<Page<T>>>;
  empty: ReactNode;
  columns?: ReactNode;
  itemKey: (item: T) => string;
  render: (item: T) => ReactNode;
}

/** Cursor-paged table. Give it a new `key` to reload after a change or a new filter. */
export function PagedList<T>(props: Props<T>) {
  const { load } = props;
  const first = useCallback((signal: AbortSignal) => load(undefined, signal), [load]);
  const { state, retry } = useResource(first);
  return (
    <ResourceView state={state} retry={retry}>
      {(page) => <Pages {...props} first={page} />}
    </ResourceView>
  );
}

function Pages<T>({ first, load, empty, columns, itemKey, render }: Props<T> & { first: Page<T> }) {
  const [items, setItems] = useState(first.items);
  const [cursor, setCursor] = useState(first.nextCursor);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<Failure | null>(null);

  async function more() {
    setBusy(true);
    setError(null);
    const result = await load(cursor ?? undefined);
    setBusy(false);
    if (!result.ok) return setError(result);
    setItems((old) => [...old, ...result.data.items]);
    setCursor(result.data.nextCursor);
  }

  if (items.length === 0) return <div className="card muted">{empty}</div>;
  return (
    <div className="f fc g3">
      <div className="tbl">
        {columns && (
          <div className="tr th hide-s" aria-hidden="true">
            {columns}
          </div>
        )}
        <ul className="plain">
          {items.map((item) => (
            <li key={itemKey(item)} className="tr">
              {render(item)}
            </li>
          ))}
        </ul>
      </div>
      {error && <ErrorPanel failure={error} onRetry={more} />}
      {cursor && (
        <div>
          <Button onClick={more} disabled={busy}>
            {busy ? "Loading…" : "Load more"}
          </Button>
        </div>
      )}
    </div>
  );
}
