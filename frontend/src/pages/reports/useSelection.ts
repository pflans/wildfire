import { useCallback, useMemo, useState } from "react";

const EMPTY: ReadonlySet<number> = new Set();

interface Held {
  scope: string;
  ids: ReadonlySet<number>;
}

export interface Selection {
  ids: ReadonlySet<number>;
  size: number;
  has: (id: number) => boolean;
  /** Select or deselect several ids at once. */
  setMany: (ids: readonly number[], selected: boolean) => void;
  /** Replace the selection. */
  replace: (ids: readonly number[]) => void;
  remove: (ids: readonly number[]) => void;
  clear: () => void;
}

/**
 * Selected report ids. The selection belongs to `scope` (the current filters): when the scope
 * changes the selection reads as empty, so nobody acts on rows the filter hides.
 */
export function useSelection(scope: string): Selection {
  const [held, setHeld] = useState<Held>({ scope, ids: EMPTY });
  const ids = held.scope === scope ? held.ids : EMPTY;

  const update = useCallback(
    (change: (current: ReadonlySet<number>) => ReadonlySet<number>) =>
      setHeld((prev) => ({ scope, ids: change(prev.scope === scope ? prev.ids : EMPTY) })),
    [scope],
  );

  return useMemo(
    () => ({
      ids,
      size: ids.size,
      has: (id) => ids.has(id),
      setMany: (list, selected) =>
        update((current) => {
          const next = new Set(current);
          for (const id of list) {
            if (selected) next.add(id);
            else next.delete(id);
          }
          return next;
        }),
      replace: (list) => update(() => new Set(list)),
      remove: (list) =>
        update((current) => {
          const drop = new Set(list);
          return new Set([...current].filter((id) => !drop.has(id)));
        }),
      clear: () => update(() => EMPTY),
    }),
    [ids, update],
  );
}
