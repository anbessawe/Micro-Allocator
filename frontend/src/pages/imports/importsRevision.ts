import { useEffect, useState } from "react";

/**
 * §12.7zk: the imports-section revision signal. A commit anywhere in the
 * section (the inbox) bumps the revision; the History tab's feeds refetch
 * when it changes — the two tabs mount on DIFFERENT routes, so a shared
 * in-page store (not a prop) is the only way the History tab learns about
 * a commit made on the Inbox tab without a context provider.
 */

let revision = 0;
const listeners = new Set<() => void>();

function emit(): void {
  for (const listener of listeners) listener();
}

/** Bump the revision (the inbox calls this after every successful commit). */
export function bumpImportsRevision(): void {
  revision += 1;
  emit();
}

/**
 * Subscribe to the revision. Returns the current value; re-renders the
 * caller on every bump. ``useSyncExternalStore``-style: the get snapshot is
 * the module-level counter, so React batches correctly.
 */
export function useImportsRevision(): number {
  const [value, setValue] = useState(revision);
  useEffect(() => {
    const listener = (): void => setValue(revision);
    listeners.add(listener);
    return () => {
      listeners.delete(listener);
    };
  }, []);
  return value;
}