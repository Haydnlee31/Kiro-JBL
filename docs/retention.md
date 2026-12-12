# Retention and practice expiry

The worker runs retention at startup and sleeps one hour between passes. With the same environment and database as the worker, preview a pass without writing:

```sh
uv run --frozen python -m kiro_api.retention --dry-run
```

Omit `--dry-run` to apply it. Cleanup is transactional. A failed pass rolls back; check the worker error and run the preview again after correcting the cause.

## Clinic data

`TRANSCRIPT_RETENTION_DAYS` defaults to 30. `--days N` overrides it for one run (minimum 1). The cutoff uses the end time of the call or companion session, not the age of individual utterances. Open sessions do not qualify.

- Deletes expired transcript segments, their translations and readbacks, ordinary and family companion turns, family session shares and corresponding replay events. Replay cleanup also handles older purges that left segment or turn events behind.
- Clears the affected conversation’s rolling staff notes and note history. Future notes can regenerate from remaining sources. Removes expired evidence from suggestions and redacts segment quotes in draft citations without changing the IDs and versions used for approval checks. Older closed suggestions lose their quotes, evidence and newer-request data.
- Retains call and session metadata, check-ins, saved companion memories, and staff safety alerts including status and severity. The alert no longer links to an expired turn or exposes its quotation in replay.
- Does not erase sent messages, chat translations, staff-authored or generated draft bodies, offers, approvals, decisions or audit records. These can include clinical information independent of the source transcript. This is not a patient deletion procedure.

The count is the number of segments and turns, not the number of database rows affected. A zero count can still accompany replay cleanup, suggestion redaction and removal of expired authentication sessions.

## Practice data

Only `APP_ENV=practice` uses workspace cleanup. `PRACTICE_TTL_MINUTES` (default 120) sets the absolute expiry at creation; `--days` does not change it. Companion jobs, reminders and queued delivery skip expired workspaces before physical deletion.

The worker counts and deletes whole expired synthetic workspaces, including their messages, approvals, audit and scheduling records, provider selection, users and authentication sessions. It checks database isolation and generated tenant ownership first. An incompatible database aborts the pass; unrecognized tenant shapes and locked workspaces are skipped. A later pass retries locked workspaces. If a workspace remains after another pass, investigate ownership and the worker logs rather than disabling safeguards.

These controls cover the application database, not backups, external services or copies already delivered to clients.
