# Kiro’s internal calendar

Enable this only if the clinic treats **Kiro as the booking calendar** for the slots it publishes. Kiro does not read or update an EHR, an external calendar, or a clinician’s personal agenda. Do not list the same availability elsewhere. A clinic that relies on another system should leave scheduling disabled and confirm appointments outside Kiro.

## Enable or disable

- On **both** the API and worker, set `APP_ENV=production` and explicitly set `SCHEDULING_PROVIDER=local` to enable Kiro bookings. Use a migrated, dedicated production database with [provisioned clinic accounts](provision.md). Never seed it.
- In production, an omitted provider, `mock`, or `disabled` disables booking. In development and practice, only `mock` (the default) enables the simulator; `local` does not. Never point the simulator at a production database.
- Restart both services together and check readiness and the reported scheduling provider. Refresh active sessions. Before switching scheduling off, withdraw outstanding offers when possible. Disabled mode hides booking controls and refuses new proposals, approvals and acceptances; it does not cancel existing appointments, stop previously approved reminders, or erase history. Patients can decline outstanding offers.

## Publish one slot

A trusted operator runs this from the repository root in a private terminal. Have the deployment supply `DATABASE_URL`, `APP_ENV=production` and `SCHEDULING_PROVIDER=local` explicitly. The command does not read a local dotenv file. Verify the clinic ID and the active doctor’s or nurse’s **user ID** against the clinic roster before publishing.

```sh
uv run --frozen python -m kiro_api.calendar_slots \
  --clinic-id "$CLINIC_ID" --clinician-id "$CLINICIAN_ID" \
  --starts-at 2030-06-03T14:00+08:00 --ends-at 2030-06-03T14:30+08:00
```

Replace both example times. Enter the clinic’s local date and time to the minute, including the UTC offset in force at **each** endpoint. The command checks both offsets against the clinic’s IANA time zone. The location prompt and clinician display name are patient-visible. Never enter patient details. Successful output contains `clinic_id` and `slot_id` only. Record the slot ID, operator and change reference in your restricted operations log. The audit event `calendar.publish_slot` identifies the slot; its correlation ID is the clinician’s user ID, not the shell operator.

Publishing serializes on the clinic row. Overlaps with existing free **or reserved** slots are refused for the same clinician ID or equivalent display name, including case and spacing variants. Adjacent slots are allowed. Use distinct, stable display names. Publication is additive only: there is no bulk import, availability withdrawal or staff offboarding sync. Verify coverage before publishing and review affected future slots and bookings before staff changes. If a slot is wrong, pause scheduling and escalate to the clinic operator rather than booking it or editing rows directly.

## Booking and recovery

Staff can pick a time in **Patient → New appointment**. The picker shows the next 21 days and omits times within 30 minutes of starting. Sending an offer does not reserve a slot. A patient must accept it while it is valid. A separately reviewed staff action requires documented patient confirmation. Kiro rechecks ownership, versions and availability under lock. A failed reschedule leaves the original booking intact. A cancellation releases its slot.

In local mode the booking, operation record, confirmation, and any approved offer reminders commit in one PostgreSQL transaction. If a connection drops, refresh the appointment and action or offer status before proposing anything new. Retry a patient response only with its original idempotency key. Do not treat an offer or an unconfirmed response as a booking. Only the simulator has a separate timeout-and-reconcile path. Local and disabled modes never replay simulator receipts. Investigate any `unknown` or persistently `executing` production action with the operator before making further changes.
