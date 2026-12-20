import { ImportsInbox } from "@/components/imports/ImportsInbox";

/**
 * §12.2 Imports hub — Inbox tab module. Kept as its own module so
 * `ImportsPage` mirrors the other section pages (one tab module per tab);
 * the queue itself lives in `ImportsInbox`.
 */
export function ImportsInboxTab() {
  return <ImportsInbox />;
}