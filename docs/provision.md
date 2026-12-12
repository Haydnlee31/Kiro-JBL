# Clinic account management for a self-hosted pilot

Only a trusted operator with shell access and the clinic deployment's database credentials should run this module. There is no provisioning HTTP endpoint, email delivery, social login, or automatic identity verification. Verify the recipient, clinic, role and approved patient assignment out of band before making a change. Keep an operator change log and use a private terminal without session recording.

Run from the repository root against a migrated database (`uv run --frozen alembic upgrade head`). Have the deployment inject `DATABASE_URL` and `APP_ENV` into the process. The CLI requires both explicitly and does not load a local dotenv file. Use `APP_ENV=production` for the pilot; use `development` only with disposable data. Never seed a pilot database. The CLI rejects `practice`, marked practice workspaces (including expired ones), clinics with synthetic patients, and addresses under `demo.kiro` or `practice.invalid`.

## Create a clinic and accounts

Each command prompts for the necessary names and email address. For a login, enter a unique password twice at the hidden terminal prompts (15–128 printable characters; leading and trailing spaces do not count toward the minimum). Use a password manager and deliver credentials to the verified recipient over an approved secure channel. Never put a password in a command, script, environment variable, support ticket or log.

The command prints JSON with IDs only after commit. Set the shell variables in these examples to the indicated IDs from successful commands, not names or addresses.

```sh
uv run --frozen python -m kiro_api.provision create-clinic --timezone Asia/Singapore
```

Use `clinic_id` as `CLINIC_ID`. Omitting `--timezone` uses `APP_TIMEZONE` (default `Asia/Singapore`).

```sh
uv run --frozen python -m kiro_api.provision create-staff --clinic-id "$CLINIC_ID" --role nurse
uv run --frozen python -m kiro_api.provision create-staff --clinic-id "$CLINIC_ID" --role doctor
```

Use the nurse's `user_id` as `NURSE_ID` and the doctor's `user_id` as `DOCTOR_ID`. Neither has patient access yet. Check any provider-admin email allowlist before granting staff credentials.

```sh
uv run --frozen python -m kiro_api.provision create-patient \
  --clinic-id "$CLINIC_ID" --staff-id "$NURSE_ID" --language zh
```

Choose `en` (English), `zh` (Mandarin) or `ms` (Malay). This creates a non-synthetic patient in the clinic's time zone, their login, one initial staff assignment and an empty conversation. The selected nurse or doctor is the conversation's primary staff member. Store `patient_id` as `PATIENT_ID`; the separate `user_id` identifies the patient **login**.

## Grant access or rotate credentials

```sh
uv run --frozen python -m kiro_api.provision assign-staff \
  --clinic-id "$CLINIC_ID" --patient-id "$PATIENT_ID" --staff-id "$DOCTOR_ID"
```

This grants access to the patient's existing conversation and records. It does not remove the previous assignment or change the primary staff member. Cross-clinic grants and duplicate assignments fail.

```sh
uv run --frozen python -m kiro_api.provision rotate-password \
  --clinic-id "$CLINIC_ID" --user-id "$USER_ID"
```

Use the staff or patient `user_id`, not `patient_id`. Rotation replaces the password, clears presence and revokes all stored login sessions for that user only. Media socket cleanup is asynchronous; explicitly hand off ongoing calls first. Disabled accounts cannot be rotated. Caregiver rotation requires an additional verification step.

## Create or recover a caregiver login

Verify identity and current control of the exact email address through the clinic's approved out-of-band process **before each creation or rotation**. `--verified-email` records your attestation; Kiro does not send a verification challenge. Keep the verification evidence in the restricted operator log. Do not use the flag for patients or staff.

```sh
uv run --frozen python -m kiro_api.provision create-caregiver \
  --clinic-id "$CLINIC_ID" --verified-email
```

Save the returned `user_id` as `CAREGIVER_ID`. The account belongs to this clinic, but creation does not link a patient or grant access to any records. The patient must still use the family invitation and sharing flow. Public caregiver signup is unavailable in production and practice.

```sh
uv run --frozen python -m kiro_api.provision rotate-password \
  --clinic-id "$CLINIC_ID" --user-id "$CAREGIVER_ID" --verified-email
```

Use this to verify an existing clinic-bound caregiver before production sign-in or to reset their password. Success records a fresh UTC verification time, replaces the password and revokes all stored sessions. It does not change family permissions. An unbound legacy account or one from another clinic cannot be claimed this way. Stop and escalate an ownership conflict rather than reusing the address or editing the database.

## Transfer calls and offboard staff

Confirm the incoming nurse is available and approved for this patient. For **each patient** whose primary is leaving, set `FORMER_ID` to the current primary's `user_id` and `NEW_NURSE_ID` to the replacement nurse's `user_id` in the same clinic.

```sh
uv run --frozen python -m kiro_api.provision transfer-primary \
  --clinic-id "$CLINIC_ID" --patient-id "$PATIENT_ID" \
  --from-staff-id "$FORMER_ID" --staff-id "$NEW_NURSE_ID"
```

This routes future calls for all the patient's conversations to the new nurse and grants patient access if not already assigned. It fails if there is no conversation, the current primary differs, or the replacement isn't a different active nurse in this clinic. **The former primary keeps access** until you remove it or disable the account.

To end one non-primary assignment while keeping the staff member's other patients and password, use the command below. It signs them out on all devices so the former patient's information cannot remain in an active workspace.

```sh
uv run --frozen python -m kiro_api.provision unassign-staff \
  --clinic-id "$CLINIC_ID" --patient-id "$PATIENT_ID" --staff-id "$FORMER_ID"
```

For a departing nurse or doctor, disable the account after transferring every primary assignment. There is no need to remove individual secondary assignments first.

```sh
uv run --frozen python -m kiro_api.provision disable-staff \
  --clinic-id "$CLINIC_ID" --staff-id "$FORMER_ID"
```

Disabling removes all remaining assignments, invalidates the password, clears presence and revokes all stored sessions, including a concurrent sign-in that committed first. Historical records and the email remain attached to the disabled identity. There is no re-enable command. Remove any separate provider-admin allowlist entry as well.

Neither command removes a primary or leaves a patient without another active staff assignment. A refused operation makes **no changes**, including to login access. Transfer responsibility and retry promptly. API maintenance ends calls when a participant loses their assignment or is disabled. This is asynchronous; arrange an explicit handoff and confirm that active calls and any LiveKit rooms have ended.

## Verify and audit

Record the returned `operation_id` with the operator identity and authorization in the restricted change log. Successful changes write `provision.*` actions to `audit_events` in the same transaction; `correlation_id` is the operation ID and `actor_id` is null because the operator is not an application user. Failed validation or a database constraint rolls the entire change back. If the connection drops during commit, check the database before retrying, especially for clinic creation. Confirm the recipient can sign in and see only the intended conversations.
