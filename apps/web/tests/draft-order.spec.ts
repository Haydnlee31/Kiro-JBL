import { expect, test } from "@playwright/test";
import type { Draft } from "@kiro/contracts";

import { Store } from "../lib/store";

function version(status: Draft["status"], revision = 1) {
  return { id: "reply", conversation_id: "chat", revision, status } as Draft;
}

test("a late draft response cannot undo the live review or delivery state", () => {
  const store = new Store();
  const current = () => store.conv("chat").drafts.reply;
  store.upsertDraft(version("needs_review"));
  store.upsertDraft(version("generating"));
  expect(current().status).toBe("needs_review");
  store.upsertDraft(version("needs_review", 2));
  store.upsertDraft(version("stale"));
  expect(current()).toEqual(version("needs_review", 2));
  store.upsertDraft(version("sent", 2));
  store.upsertDraft(version("queued", 2));
  store.upsertDraft(version("needs_review", 2));
  expect(current().status).toBe("sent");
});

test("an invalidated or dismissed draft stays closed on replay", () => {
  for (const status of ["stale", "failed"] as const) {
    const store = new Store();
    store.upsertDraft(version(status));
    store.upsertDraft(version("generating"));
    expect(store.conv("chat").drafts.reply.status).toBe(status);
    store.upsertDraft(version("rejected"));
    store.upsertDraft(version(status));
    expect(store.conv("chat").drafts.reply.status).toBe("rejected");
  }
});
