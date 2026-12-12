import asyncio
import getpass
import json
import uuid
import warnings
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from kiro_api import provision
from kiro_api.auth import _actor_from_token, accessible_conversation_ids, create_session
from kiro_api.config import Settings, use_settings
from kiro_api.core import AppError, verify_password
from kiro_api.db import session_scope
from kiro_api.domain.calls import staff_online, start_call
from kiro_api.models import (
    AuditEvent,
    AuthSession,
    Conversation,
    FamilyLink,
    Organization,
    Patient,
    PracticeWorkspace,
    StaffAssignment,
    User,
)
from sqlalchemy import select

PASSWORD = "private test passphrase"


def address() -> str:
    return f"{uuid.uuid4().hex}@example.org"


@pytest.fixture(autouse=True)
def isolated_settings():
    with use_settings(Settings(_env_file=None)):
        yield


@pytest.fixture
def invoke(monkeypatch, capsys):
    async def command(*args, fields=(), password=PASSWORD, confirm=None, error=None):
        prompts = iter(fields)
        secrets = iter([password, password if confirm is None else confirm])
        monkeypatch.setattr("builtins.input", lambda: next(prompts))
        monkeypatch.setattr(getpass, "getpass", lambda prompt: next(secrets))
        status = await provision.run([str(arg) for arg in args])
        output = capsys.readouterr()
        for private in (*fields, password, confirm):
            if private and private.strip():
                assert private not in output.out + output.err
        assert "scrypt$" not in output.err
        if error:
            assert status == 1 and not output.out and error in output.err
            return None
        assert status == 0, output.err
        return {key: uuid.UUID(value) for key, value in json.loads(output.out).items()}

    return command


@pytest.fixture
async def clinic(invoke):
    created = await invoke("create-clinic", "--timezone", "Asia/Tokyo", fields=("Orchid Clinic",))
    clinic_id = created["clinic_id"]
    staff = await invoke(
        "create-staff", "--clinic-id", clinic_id, "--role", "nurse", fields=("Sam Lee", address())
    )
    email = address()
    patient = await invoke(
        "create-patient",
        "--clinic-id",
        clinic_id,
        "--staff-id",
        staff["user_id"],
        "--language",
        "zh",
        fields=("林先生", f" {email.upper()} "),
    )
    return {**patient, "email": email, "clinic_id": clinic_id, "staff_id": staff["user_id"]}


async def audited(db, result):
    events = await db.scalars(
        select(AuditEvent).where(AuditEvent.correlation_id == str(result["operation_id"]))
    )
    return {(event.action, event.entity_id) for event in events if event.actor_id is None}


async def test_transfer_reroutes_stale_call_then_unassign_revokes_only_one_patient(clinic, invoke):
    scope = ("--clinic-id", clinic["clinic_id"])
    target = (*scope, "--patient-id", clinic["patient_id"])
    former = clinic["staff_id"]
    nurse = await invoke("create-staff", *scope, "--role", "nurse", fields=("New nurse", address()))
    replacement = nurse["user_id"]
    other = await invoke(
        "create-patient", *scope, "--staff-id", former, "--language", "en", fields=("Other", address())
    )
    transfer = ("transfer-primary", *target, "--from-staff-id", former, "--staff-id", replacement)
    revoke = ("unassign-staff", *target, "--staff-id", former)
    await invoke(*revoke, error="Transfer primary")
    await invoke("disable-staff", *scope, "--staff-id", former, error="Transfer primary")
    async with session_scope() as db:
        stale = await db.get(Conversation, clinic["conversation_id"])
        patient = await db.get(User, clinic["user_id"])
        changed = await invoke(*transfer)
        await invoke(*transfer, error="current primary")
        call = await start_call(db, stale, patient, "zh")
        assert call.callee_user_id == replacement
        assert await db.get(StaffAssignment, clinic["assignment_id"]) is not None
        assert await accessible_conversation_ids(db, await db.get(User, replacement)) == [stale.id]
        assert await audited(db, changed) == {
            ("provision.transfer_primary", stale.id),
            ("provision.transfer_primary_from", former),
            ("provision.transfer_primary_to", replacement),
            ("provision.assign_staff", changed["assignment_id"]),
        }

    async with session_scope() as db:
        stale_token, _ = await create_session(db, await db.get(User, former))
    removed = await invoke(*revoke)
    await invoke(*revoke, error="No such staff assignment")
    async with session_scope() as db:
        assert await _actor_from_token(db, stale_token) is None
        staff = await db.get(User, former)
        assert await accessible_conversation_ids(db, staff) == [other["conversation_id"]]
        assert await db.get(StaffAssignment, clinic["assignment_id"]) is None
        assert (await db.get(Conversation, stale.id)).assigned_staff_id == replacement
        assert await audited(db, removed) == {
            ("provision.unassign_staff", clinic["assignment_id"]),
            ("provision.revoke_staff_access", former),
            ("provision.revoke_patient_access", clinic["patient_id"]),
        }
        with pytest.raises(AppError) as refused:
            await start_call(db, stale, staff, "zh")
        assert refused.value.status_code == 404


async def test_disable_revokes_grants_and_sessions_and_blocks_reprovisioning(clinic, invoke):
    scope = ("--clinic-id", clinic["clinic_id"])
    target = (*scope, "--patient-id", clinic["patient_id"])
    former = clinic["staff_id"]
    nurse = await invoke("create-staff", *scope, "--role", "nurse", fields=("New nurse", address()))
    replacement = nurse["user_id"]
    grant = await invoke("assign-staff", *target, "--staff-id", replacement)
    async with session_scope() as db:
        staff = await db.get(User, former)
        staff.last_seen_at = datetime.now(UTC)
        first, _ = await create_session(db, staff)
        second, _ = await create_session(db, staff)
        unaffected, _ = await create_session(db, await db.get(User, replacement))

    disable = ("disable-staff", *scope, "--staff-id", former)
    await invoke(*disable, error="Transfer primary")
    async with session_scope() as db:
        assert (await _actor_from_token(db, first)).id == former
        assert (await _actor_from_token(db, second)).id == former
    transfer = ("transfer-primary", *target, "--from-staff-id", former, "--staff-id", replacement)
    assert (await invoke(*transfer))["assignment_id"] == grant["assignment_id"]
    result = await invoke(*disable)
    async with session_scope() as db:
        disabled = await db.get(User, former)
        assert disabled.disabled_at.tzinfo is not None and disabled.last_seen_at is None
        assert not verify_password(PASSWORD, disabled.password_hash)
        assert await db.scalar(select(AuthSession.id).where(AuthSession.user_id == former)) is None
        assert (await _actor_from_token(db, unaffected)).id == replacement
        assert await db.get(StaffAssignment, clinic["assignment_id"]) is None
        assert await audited(db, result) == {
            ("provision.disable_staff", former),
            ("provision.unassign_staff", clinic["assignment_id"]),
            ("provision.revoke_patient_access", clinic["patient_id"]),
        }
    await invoke(*disable, error="No eligible account")
    await invoke("assign-staff", *target, "--staff-id", former, error="No eligible account")
    await invoke("rotate-password", *scope, "--user-id", former, error="No eligible account")
    await invoke(
        "create-patient",
        *scope,
        "--staff-id",
        former,
        "--language",
        "en",
        fields=("New patient", address()),
        error="No eligible account",
    )
    await invoke(
        "transfer-primary",
        *target,
        "--from-staff-id",
        replacement,
        "--staff-id",
        former,
        error="No eligible account",
    )


async def test_reject_foreign_or_nonstaff_targets_and_disabled_call_routes(clinic, invoke):
    scope = ("--clinic-id", clinic["clinic_id"])
    target = (*scope, "--patient-id", clinic["patient_id"])
    other = await invoke("create-clinic", fields=("Other clinic",))
    nurse = await invoke(
        "create-staff", "--clinic-id", other["clinic_id"], "--role", "nurse", fields=("Nurse", address())
    )
    doctor = await invoke("create-staff", *scope, "--role", "doctor", fields=("Doctor", address()))
    transfer = ("transfer-primary", *target, "--from-staff-id", clinic["staff_id"], "--staff-id")
    for invalid in (nurse["user_id"], clinic["user_id"]):
        await invoke("disable-staff", *scope, "--staff-id", invalid, error="No eligible account")
        await invoke("unassign-staff", *target, "--staff-id", invalid, error="No eligible account")
        await invoke(*transfer, invalid, error="No eligible account")
    await invoke(*transfer, doctor["user_id"], error="No eligible account")
    await invoke(*transfer, clinic["staff_id"], error="different primary")
    async with session_scope() as db:
        staff = await db.get(User, clinic["staff_id"])
        staff.disabled_at = staff.last_seen_at = datetime.now(UTC)
        assert not await staff_online(db, staff.id)
        conversation = await db.get(Conversation, clinic["conversation_id"])
        with pytest.raises(AppError) as refused:
            await start_call(db, conversation, await db.get(User, clinic["user_id"]), "zh")
        assert refused.value.detail["code"] == "staff_unavailable"


async def test_disable_refuses_to_orphan_any_patient_and_preserves_all_access(clinic, invoke):
    scope = ("--clinic-id", clinic["clinic_id"])
    doctor = await invoke("create-staff", *scope, "--role", "doctor", fields=("Doctor", address()))
    staff = ("--staff-id", doctor["user_id"])
    other = await invoke(
        "create-patient",
        *scope,
        "--staff-id",
        clinic["staff_id"],
        "--language",
        "en",
        fields=("Other", address()),
    )
    for patient in (clinic, other):
        await invoke("assign-staff", *scope, *staff, "--patient-id", patient["patient_id"])
    async with session_scope() as db:
        await db.delete(await db.get(StaffAssignment, other["assignment_id"]))
        token, _ = await create_session(db, await db.get(User, doctor["user_id"]))

    await invoke("disable-staff", *scope, *staff, error="another active staff member")
    async with session_scope() as db:
        actor = await _actor_from_token(db, token)
        assert set(await accessible_conversation_ids(db, actor.user)) == {
            clinic["conversation_id"],
            other["conversation_id"],
        }
    await invoke(
        "assign-staff", *scope, "--staff-id", clinic["staff_id"], "--patient-id", other["patient_id"]
    )
    result = await invoke("disable-staff", *scope, *staff)
    async with session_scope() as db:
        assert await _actor_from_token(db, token) is None
        assert (
            await db.scalar(
                select(StaffAssignment.id).where(StaffAssignment.staff_user_id == doctor["user_id"])
            )
            is None
        )
        events = await audited(db, result)
        assert {target for action, target in events if action == "provision.revoke_patient_access"} == {
            clinic["patient_id"],
            other["patient_id"],
        }


async def test_disable_waits_for_inflight_login_and_revokes_its_session(clinic, invoke, monkeypatch):
    from kiro_api.main import app
    from kiro_api.routers import auth

    scope = ("--clinic-id", clinic["clinic_id"])
    email = address()
    staff = await invoke("create-staff", *scope, "--role", "doctor", fields=("Doctor", email))
    user_id = staff["user_id"]
    signing_in = asyncio.Event()
    disabling = asyncio.Event()
    original_account = provision._account

    async def paused_session(*args, **kwargs):
        signing_in.set()
        await disabling.wait()
        return await create_session(*args, **kwargs)

    async def check_lock(db, *args):
        available = await db.scalar(
            select(User.id).where(User.id == user_id).with_for_update(skip_locked=True)
        )
        assert available is None
        disabling.set()
        return await original_account(db, *args)

    async def disable():
        await signing_in.wait()
        await invoke("disable-staff", *scope, "--staff-id", user_id)

    monkeypatch.setattr(auth, "create_session", paused_session)
    monkeypatch.setattr(provision, "_account", check_lock)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        credentials = {"email": email, "password": PASSWORD}
        async with asyncio.timeout(10), asyncio.TaskGroup() as tasks:
            login = tasks.create_task(client.post("/v1/auth/login", json=credentials))
            tasks.create_task(disable())
        assert login.result().status_code == 200
        assert (await client.get("/v1/me")).status_code == 401
        assert (await client.post("/v1/auth/login", json=credentials)).status_code == 401
    async with session_scope() as db:
        assert await db.scalar(select(AuthSession.id).where(AuthSession.user_id == user_id)) is None


async def test_onboard_and_grant_additional_access(clinic, invoke):
    clinic_id = clinic["clinic_id"]
    doctor = await invoke(
        "create-staff", "--clinic-id", clinic_id, "--role", "doctor", fields=("Dr Tan", address())
    )
    async with session_scope() as db:
        organization = await db.get(Organization, clinic_id)
        patient = await db.get(Patient, clinic["patient_id"])
        user = await db.get(User, clinic["user_id"])
        staff = await db.get(User, clinic["staff_id"])
        conversation = await db.get(Conversation, clinic["conversation_id"])
        assignment = await db.get(StaffAssignment, clinic["assignment_id"])
        assert patient.org_id == user.org_id == staff.org_id == conversation.org_id == organization.id
        assert not patient.synthetic and patient.timezone == organization.timezone == "Asia/Tokyo"
        assert patient.preferred_language == user.ui_language == "zh" and patient.script == "Hans"
        assert patient.display_name == user.display_name == "林先生"
        assert patient.id == user.patient_id == conversation.patient_id == assignment.patient_id
        assert conversation.clinic_name == organization.name == "Orchid Clinic"
        assert staff.id == conversation.assigned_staff_id == assignment.staff_user_id
        assert user.role == "patient" and user.email == clinic["email"] and staff.role == "nurse"
        assert verify_password(PASSWORD, user.password_hash) and verify_password(
            PASSWORD, staff.password_hash
        )
        assert await accessible_conversation_ids(db, staff) == [conversation.id]
        assert await accessible_conversation_ids(db, user) == [conversation.id]
        assert await accessible_conversation_ids(db, await db.get(User, doctor["user_id"])) == []
        audit = await db.scalars(
            select(AuditEvent).where(AuditEvent.correlation_id == str(clinic["operation_id"]))
        )
        assert {(event.action, event.entity_id, event.actor_id) for event in audit} == {
            ("provision.create_patient", patient.id, None),
            ("provision.create_patient_login", user.id, None),
            ("provision.create_conversation", conversation.id, None),
            ("provision.assign_staff", assignment.id, None),
        }

    grant = (
        "assign-staff",
        "--clinic-id",
        clinic_id,
        "--staff-id",
        doctor["user_id"],
        "--patient-id",
        patient.id,
    )
    await invoke(*grant)
    await invoke(*grant, error="Conflict")
    async with session_scope() as db:
        assert await accessible_conversation_ids(db, await db.get(User, doctor["user_id"])) == [
            conversation.id
        ]
        assert (await db.get(Conversation, conversation.id)).assigned_staff_id == staff.id


async def test_rotate_revokes_all_target_sessions_only(clinic, invoke):
    async with session_scope() as db:
        staff = await db.get(User, clinic["staff_id"])
        staff.last_seen_at = datetime.now(UTC)
        first, _ = await create_session(db, staff)
        second, _ = await create_session(db, staff)
        patient_token, _ = await create_session(db, await db.get(User, clinic["user_id"]))

    rotate = ("rotate-password", "--clinic-id", clinic["clinic_id"], "--user-id", staff.id)
    await invoke(*rotate, error="different password")
    replacement = "a second private passphrase"
    result = await invoke(*rotate, password=replacement)
    async with session_scope() as db:
        assert await _actor_from_token(db, first) is None and await _actor_from_token(db, second) is None
        assert (await _actor_from_token(db, patient_token)).id == clinic["user_id"]
        updated = await db.get(User, staff.id)
        assert updated.last_seen_at is None and verify_password(replacement, updated.password_hash)
        assert not verify_password(PASSWORD, updated.password_hash)
        event = await db.scalar(
            select(AuditEvent).where(AuditEvent.correlation_id == str(result["operation_id"]))
        )
        assert event.action == "provision.rotate_password" and event.entity_id == staff.id


async def test_caregiver_creation_and_rotation_require_verified_email(clinic, invoke, capsys):
    from kiro_api.main import app

    scope = ("--clinic-id", clinic["clinic_id"])
    create = ("create-caregiver", *scope)
    for flags in ([], ["--verified"]):
        with pytest.raises(SystemExit) as refused:
            await provision.run([*map(str, create), *flags])
        assert refused.value.code == 2 and not capsys.readouterr().out

    email = address()
    result = await invoke(*create, "--verified-email", fields=("Caregiver", email))
    user_id = result["user_id"]
    async with session_scope() as db:
        user = await db.get(User, user_id)
        assert user.role == "caregiver" and user.org_id == clinic["clinic_id"] and user.patient_id is None
        assert user.email == email and user.caregiver_verified_at.tzinfo is not None
        assert await db.scalar(select(FamilyLink.id).where(FamilyLink.caregiver_id == user_id)) is None
        assert await audited(db, result) == {
            ("provision.create_caregiver", user_id),
            ("provision.verify_caregiver_email", user_id),
        }
        token, _ = await create_session(db, user)
        user.caregiver_verified_at = None

    rotate = ("rotate-password", *scope, "--user-id", user_id)
    replacement = "another private passphrase"
    await invoke(*rotate, password=replacement, error="--verified-email")
    await invoke(*rotate, "--verified-email", error="different password")
    other = await invoke("create-clinic", fields=("Other Clinic",))
    await invoke(
        "rotate-password",
        "--clinic-id",
        other["clinic_id"],
        "--user-id",
        user_id,
        "--verified-email",
        password=replacement,
        error="No eligible account",
    )
    await invoke(
        "rotate-password",
        *scope,
        "--user-id",
        clinic["user_id"],
        "--verified-email",
        password=replacement,
        error="only for caregivers",
    )
    await invoke("disable-staff", *scope, "--staff-id", user_id, error="No eligible account")
    async with session_scope() as db:
        user = await db.get(User, user_id)
        assert user.caregiver_verified_at is None and verify_password(PASSWORD, user.password_hash)
        assert (await _actor_from_token(db, token)).id == user_id

    production = Settings(_env_file=None, app_env="production", demo_controls_enabled=False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        with use_settings(production):
            login = "/v1/auth/login"
            assert (await client.post(login, json={"email": email, "password": PASSWORD})).status_code == 401
            rotated = await invoke(*rotate, "--verified-email", password=replacement)
            signed_in = await client.post(login, json={"email": email, "password": replacement})
            assert signed_in.status_code == 200 and signed_in.json()["role"] == "caregiver"
    async with session_scope() as db:
        user = await db.get(User, user_id)
        assert user.caregiver_verified_at.tzinfo is not None and verify_password(
            replacement, user.password_hash
        )
        assert await _actor_from_token(db, token) is None
        assert await audited(db, rotated) == {
            ("provision.rotate_password", user_id),
            ("provision.verify_caregiver_email", user_id),
        }


async def test_caregiver_rotation_never_claims_an_unbound_account(clinic, invoke):
    async with session_scope() as db:
        patient = await db.get(User, clinic["user_id"])
        unbound = User(
            role="caregiver", display_name="Unbound", email=address(), password_hash=patient.password_hash
        )
        db.add(unbound)
    await invoke(
        "rotate-password",
        "--clinic-id",
        clinic["clinic_id"],
        "--user-id",
        unbound.id,
        "--verified-email",
        password="another private passphrase",
        error="No eligible account",
    )
    async with session_scope() as db:
        account = await db.get(User, unbound.id)
        assert account.org_id is None and account.caregiver_verified_at is None
        assert verify_password(PASSWORD, account.password_hash)


async def test_refuse_wrong_clinic_or_role_and_roll_back_duplicate_patient(clinic, invoke):
    other = await invoke("create-clinic", fields=("Other Clinic",))
    other_id = other["clinic_id"]
    doctor = await invoke(
        "create-staff", "--clinic-id", other_id, "--role", "doctor", fields=("Dr Wu", address())
    )
    await invoke(
        "assign-staff",
        "--clinic-id",
        other_id,
        "--staff-id",
        doctor["user_id"],
        "--patient-id",
        clinic["patient_id"],
        error="Patient not found",
    )
    await invoke(
        "rotate-password",
        "--clinic-id",
        other_id,
        "--user-id",
        clinic["user_id"],
        error="No eligible account",
    )
    create = ("create-patient", "--clinic-id", clinic["clinic_id"], "--language", "ms", "--staff-id")
    for invalid in (doctor["user_id"], clinic["user_id"]):
        await invoke(*create, invalid, fields=("New patient", address()), error="No eligible account")
    await invoke(*create, clinic["staff_id"], fields=("Duplicate patient", clinic["email"]), error="Conflict")
    async with session_scope() as db:
        patients = await db.scalars(select(Patient.id).where(Patient.org_id == clinic["clinic_id"]))
        assert patients.all() == [clinic["patient_id"]]
        conversations = await db.scalars(
            select(Conversation.id).where(Conversation.org_id == clinic["clinic_id"])
        )
        assert conversations.all() == [clinic["conversation_id"]]
        assert await accessible_conversation_ids(db, await db.get(User, doctor["user_id"])) == []


async def test_practice_workspace_is_protected_even_outside_practice_environment(clinic, invoke):
    async with session_scope() as db:
        db.add(
            PracticeWorkspace(
                org_id=clinic["clinic_id"],
                patient_user_id=clinic["user_id"],
                staff_user_id=clinic["staff_id"],
                expires_at=datetime.now(UTC) + timedelta(hours=1),
            )
        )
    common = ("--clinic-id", clinic["clinic_id"])
    await invoke("create-staff", *common, "--role", "doctor", fields=("Dr Lee", address()), error="practice")
    await invoke(
        "create-caregiver", *common, "--verified-email", fields=("Caregiver", address()), error="practice"
    )
    await invoke("disable-staff", *common, "--staff-id", clinic["staff_id"], error="practice")
    await invoke(
        "create-patient",
        *common,
        "--language",
        "en",
        "--staff-id",
        clinic["staff_id"],
        fields=("New patient", address()),
        error="practice",
    )
    await invoke(
        "assign-staff",
        *common,
        "--patient-id",
        clinic["patient_id"],
        "--staff-id",
        clinic["staff_id"],
        error="practice",
    )
    await invoke("rotate-password", *common, "--user-id", clinic["user_id"], error="practice")


async def test_production_patient_rotation_and_legacy_synthetic_clinic_protection(
    clinic, invoke, monkeypatch
):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DEMO_CONTROLS_ENABLED", "false")
    rotate = ("rotate-password", "--clinic-id", clinic["clinic_id"], "--user-id", clinic["user_id"])
    replacement = "new patient passphrase"
    await invoke(*rotate, password=replacement)
    async with session_scope() as db:
        patient = await db.get(Patient, clinic["patient_id"])
        patient.synthetic = True
    await invoke(*rotate, error="synthetic clinic")
    async with session_scope() as db:
        user = await db.get(User, clinic["user_id"])
        assert verify_password(replacement, user.password_hash)


@pytest.mark.parametrize(
    ("email", "error"),
    [
        ("user@DEMO.kiro", "reserved"),
        ("user@practice.INVALID", "reserved"),
        ("user@sub.practice.invalid", "reserved"),
        ("user@demo.kiro.", "valid email"),
        ("user@invalid", "valid email"),
        ("two@@example.org", "valid email"),
        ("user name@example.org", "valid email"),
        ("user@-bad.example", "valid email"),
        ("x" * 201, "printable"),
    ],
)
async def test_invalid_and_reserved_email_is_rejected_before_lookup(invoke, email, error):
    await invoke(
        "create-staff",
        "--clinic-id",
        uuid.uuid4(),
        "--role",
        "nurse",
        fields=("Operator Test", email),
        error=error,
    )


async def test_refuse_insecure_inputs_and_missing_or_practice_config(invoke, monkeypatch, capsys):
    target = ("rotate-password", "--clinic-id", uuid.uuid4(), "--user-id", uuid.uuid4())
    await invoke(*target, password="too short", error="15–128")
    await invoke(*target, confirm="a different passphrase", error="do not match")
    await invoke("create-clinic", "--timezone", "Bad/Timezone", error="IANA")
    await invoke("create-clinic", fields=("   ",), error="printable")
    for invalid in (
        [*map(str, target), "--password", PASSWORD],
        ["create-staff", "--clinic-id", str(uuid.uuid4()), "--role", "caregiver"],
        [
            "create-patient",
            "--clinic-id",
            str(uuid.uuid4()),
            "--staff-id",
            str(uuid.uuid4()),
            "--language",
            "xx",
        ],
    ):
        with pytest.raises(SystemExit):
            await provision.run(invalid)
        assert PASSWORD not in capsys.readouterr().err

    def insecure(prompt):
        warnings.warn("Would echo password", getpass.GetPassWarning, stacklevel=2)
        pytest.fail("Fell back to an echoed password")

    monkeypatch.setattr(getpass, "getpass", insecure)
    assert await provision.run(list(map(str, target))) == 1
    assert "secure terminal" in capsys.readouterr().err
    monkeypatch.setenv("APP_ENV", "practice")
    await invoke("create-clinic", error="disabled in practice")
    monkeypatch.delenv("DATABASE_URL")
    await invoke("create-clinic", error="required")
