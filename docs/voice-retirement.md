# Retiring personal and family voices

Revision `0010` removes personal Gemini voice replication and Inworld family voices. It does **not** contact either provider or delete their resources. The interpreter still uses the speaker’s stock voice preference. Standard Kiro voice, message read-aloud, calls and captions remain independent of family companions, which now accept text only.

## Cutover

1. Identify every deployment, database, historical Gemini project and Inworld workspace used for enrollment. Arrange restricted operator access before retiring credentials. Keep an encrypted, access-controlled backup under the normal retention policy. Do not run a demo reset to perform this migration.
2. Stop the old web/API and workers, drain enrollment and deletion requests, and close active sockets. Do not mix old and new binaries during migration. A create may have succeeded remotely even if Kiro never received its response.
3. Run `alembic upgrade head` once with the migration owner, not a web client. Allow a maintenance window for exclusive table locks. PostgreSQL needs temporary-table privileges and, if cleanup records exist, permission to create a schema. Use an owner separate from application roles. If the archive cannot be created, the transaction fails without discarding the original identifiers. Resolve the permissions or schema collision; do not stamp past `0010`.
4. Start the updated services and web client. Remove `INWORLD_API_KEY` and `INWORLD_TTS_MODEL` from runtime/deployment configuration, including old revisions. Keep any credentials needed for operator cleanup outside the application. Do not revoke credentials still required for unrelated services.

The migration ends only active family voice sessions (`feature_retired`), leaving their turns, sharing decisions and historical mode intact. Active family text and standard Kiro sessions, links, agent names and settings remain. Existing audit and conversation history is not rewritten. The old enrollment, consent, preview and deletion APIs and background deletion worker no longer exist.

## Provider cleanup

As the migration owner, check `SELECT to_regclass('kiro_voice_retirement.cleanup');`. A null result means no archive was created or it was already removed; **it does not prove remote deletion**. For an existing archive, use a secure, non-logged operator session:

```sql
SELECT provider, provider_voice_id, enrollment_key
FROM kiro_voice_retirement.cleanup
ORDER BY provider, provider_voice_id, enrollment_key;
```

Only cleanup identifiers are retained, not user names, account links, recordings or consent flags. The inventory includes hidden agents and outstanding jobs, including key-only reservations after ambiguous creates. Exact synthetic demo IDs are skipped. The schema is outside the application models and demo reset; public access is revoked and row-level security is enabled without client policies. Check role grants and keep the schema out of any exposed database API. Do not paste identifiers into application logs, tickets or chat.

- **Gemini:** In the original project, verify ownership and delete each listed replicated voice by ID via authorized provider administration. Reconcile the project inventory against earlier deployments and failed or replaced enrollments; the previous application stored only the latest successful ID per user. A display name alone is not proof of ownership.
- **Inworld:** In the original workspace, verify each resource is an owned custom voice. For missing IDs, match the exact enrollment key to the provider display name across the full inventory. Recheck after outstanding operations settle; a single lookup miss after a timeout is not confirmation. Resolve every matching resource, including duplicate or late creates. Do not delete stock voices or another application’s resources.
- **Both:** Confirm deletion or verified absence in the correct account. Escalate ambiguous matches, unavailable workspaces and provider-held source or consent recordings to the provider administrator. Track unresolved items securely and retain their identifiers until resolved. Reconcile even if the archive is empty: an interrupted request or prior best-effort deletion can leave a resource with no local ID.

Once all deletions are verified, record completion without retaining raw IDs, retire unused provider credentials, remove temporary exports, and as the migration owner drop `kiro_voice_retirement.cleanup` and then the empty `kiro_voice_retirement` schema **without `CASCADE`**. Keep backups restricted until expiry; reconcile again after restoring any pre-retirement backup.

Downgrading to `0009` restores empty columns and an empty job table only. It does not restore consents, reattach IDs, reopen sessions or discard an unresolved archive. A later upgrade with new cleanup candidates refuses to overwrite an existing archive; reconcile it first.
