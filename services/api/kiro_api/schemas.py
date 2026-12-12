"""Canonical API + event contracts. TypeScript types are generated from the OpenAPI document built from these.

Owner: backend/lead. Do not hand-write competing client types; run `pnpm contracts` after changing this file.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Literal, Union

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

Role = Literal["patient", "nurse", "doctor", "caregiver"]
LangCode = str  # 'en' | 'zh' | 'yue' | 'nan'
InputLang = Literal["ms", "en", "zh"]


def _strip_nonempty(v: str) -> str:
    v = v.strip()
    if not v:
        raise ValueError("must not be blank")
    return v


def _valid_time(v: str) -> str:
    from datetime import time as _t

    _t.fromisoformat(v)  # raises ValueError for 25:99 etc.
    return v


NonBlank = Annotated[str, AfterValidator(_strip_nonempty)]
LocalTime = Annotated[str, Field(pattern=r"^\d{2}:\d{2}$"), AfterValidator(_valid_time)]


class Model(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# ---------------------------------------------------------------- auth / identity


class LoginRequest(BaseModel):
    email: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=1, max_length=256)


class DemoAccount(Model):
    email: str
    display_name: str
    role: Role
    ui_language: str


class SignInOptions(Model):
    practice: bool
    caregiver_signup: bool
    demo_accounts: list[DemoAccount]


class DemoLoginRequest(Model):
    email: str = Field(max_length=200)


class PracticeStart(Model):
    role: Literal["patient", "nurse"]
    language: InputLang = "en"


class PracticePair(Model):
    code: str
    role: Literal["patient", "nurse"]
    expires_at: datetime


class PracticeJoin(Model):
    code: str = Field(min_length=1, max_length=32)


class DemoSignInOptions(Model):
    family_example: bool


class ProviderSelection(Model):
    provider: Literal["gemini", "openai", "default"]


class ProviderOptions(Model):
    active: Literal["gemini", "openai"]
    default: Literal["gemini", "openai"]
    configured: list[Literal["gemini", "openai"]]
    overridden: bool


class LanguageCapability(Model):
    code: LangCode
    label: str
    native_label: str
    status: Literal["supported", "experimental", "unavailable"]
    note: str


class Me(Model):
    id: uuid.UUID
    display_name: str
    role: Role
    patient_id: uuid.UUID | None
    preferred_language: LangCode
    capabilities: list[str]
    csrf_token: str
    session_expires_at: datetime | None = None
    practice_expires_at: datetime | None = None


class ServiceStatus(Model):
    ai_mode: Literal["mock", "live"]
    ai_available: bool
    ai_detail: str
    transcription_model: str | None
    text_model: str | None
    tts_enabled: bool
    media_available: bool
    scheduling_provider: str
    delivery_provider: str
    languages: list[LanguageCapability]
    clock: dict
    worker_heartbeat_at: datetime | None
    caption_latency: dict | None = None  # staff only: measured p50/p95 from real calls on this machine


# ---------------------------------------------------------------- conversations & chat


class PersonRef(Model):
    id: uuid.UUID
    display_name: str
    role: str


class ConversationOut(Model):
    id: uuid.UUID
    clinic_name: str
    patient: PersonRef
    patient_id: uuid.UUID
    patient_language: LangCode
    assigned_staff: PersonRef
    staff_online: bool
    last_sequence: int
    open_call_id: uuid.UUID | None
    open_callbacks: int = 0
    last_message_preview: str | None = None
    last_message_at: datetime | None = None
    # Staff only (always 0 for patients): open Kiro Companion alerts for this patient.
    open_alerts: int = 0
    urgent_alerts: int = 0
    # Staff only (always 0 for patients): Kiro appointment suggestions awaiting a staff tap.
    open_suggestions: int = 0


class MachineTranslation(Model):
    """Provisional machine rendering. Never presented as clinically approved."""

    target_language: LangCode
    text: str | None
    status: Literal["ready", "failed", "unavailable", "pending"]
    provider: str
    source_revision: int
    clarification_needed: bool = False
    uncertain_spans: list[str] = []
    critical_entities: list[str] = []


class MessageOut(Model):
    id: uuid.UUID
    conversation_id: uuid.UUID
    sender: PersonRef | None
    sender_role: str
    # "offer": app-authored appointment offer sent by a staff tap (Amendment B); see `offer`
    origin: Literal["human", "approved_reply", "approved_summary", "action_result", "reminder", "call_event", "offer"]
    text: str
    language: LangCode
    approved_counterpart_text: str | None
    approved_counterpart_language: LangCode | None
    reviewer_name: str | None
    reviewer_role: str | None
    card: dict | None
    call_id: uuid.UUID | None
    created_at: datetime
    translation: MachineTranslation | None = None
    speech_available: bool = False
    # Amendment B: structured appointment offer card (present on the app-authored offer message; status is live).
    offer: OfferOut | None = None


class MessagePage(Model):
    items: list[MessageOut]
    next_before: datetime | None


class SendMessageRequest(BaseModel):
    text: NonBlank = Field(min_length=1, max_length=4000)
    language: InputLang | None = None
    client_id: str | None = Field(default=None, max_length=64, description="Idempotency key for retries")


class CallbackRequestIn(BaseModel):
    kind: Literal["callback", "message"] = "callback"
    note: str | None = Field(default=None, max_length=1000)
    call_id: uuid.UUID | None = None


class CallbackOut(Model):
    id: uuid.UUID
    conversation_id: uuid.UUID
    call_id: uuid.UUID | None
    note: str | None
    status: str
    created_at: datetime


# ---------------------------------------------------------------- calls


CallStatus = Literal["ringing", "accepted", "active", "reconnecting", "ended", "declined", "missed", "cancelled", "failed"]


class CallOut(Model):
    id: uuid.UUID
    conversation_id: uuid.UUID
    caller: PersonRef
    callee: PersonRef
    status: CallStatus
    end_reason: str | None
    version: int
    patient_language: LangCode
    staff_language: LangCode
    patient_consent: bool | None
    staff_consent: bool | None
    caller_in_room: bool
    callee_in_room: bool
    assist_status: str
    created_at: datetime
    accepted_at: datetime | None
    active_at: datetime | None
    ended_at: datetime | None
    ring_timeout_s: int
    # Amendment B: participants who turned on "Hear Kiro" (interpreter voice in their own ear).
    interpreter_listeners: list[uuid.UUID] = []
    # Listeners for whom interpreting actually runs now: enabled AND both consents given AND call active.
    interpreter_active_for: list[uuid.UUID] = []


class InterpreterRequest(BaseModel):
    enabled: bool


class StartCallRequest(BaseModel):
    patient_language: LangCode | None = None


class CallTransitionRequest(BaseModel):
    expected_version: int


class LiveKitMedia(BaseModel):
    url: str
    token: str
    identity: Literal["caller", "callee"]


class StunServer(BaseModel):
    urls: list[str]


class TurnServer(StunServer):
    username: str
    credential: str


class MediaTokenOut(BaseModel):
    url: str
    token: str
    room: str
    identity: str
    expires_in_s: int
    provider: Literal["webrtc", "livekit"] = "webrtc"
    livekit: LiveKitMedia | None = None
    ice_servers: list[TurnServer | StunServer] = Field(default_factory=list)


class ConsentRequest(BaseModel):
    consent: bool


class TranscriptSegmentOut(Model):
    id: uuid.UUID
    call_id: uuid.UUID
    speaker_role: str
    speaker: PersonRef | None
    utterance_seq: int
    revision: int
    # "suppressed": recognised as the other person's voice leaking into this microphone (echo); hidden by clients
    state: Literal["partial", "final", "corrected", "gap", "failed", "suppressed"]
    text: str
    machine_text: str | None
    language: LangCode
    timing_kind: str
    started_at: datetime
    ended_at: datetime | None
    provider: str
    provider_confidence: float | None
    uncertainty_reasons: list[str]
    flagged: bool
    correction_reason: str | None
    translation: MachineTranslation | None = None
    shown_to_listener_at: datetime | None = None


class ReadbackOut(Model):
    """Read-back handshake: the listener confirms a critical caption (numbers, times, dates, medicines)."""

    id: uuid.UUID
    call_id: uuid.UUID
    segment_id: uuid.UUID
    segment_revision: int
    speaker_user_id: uuid.UUID | None
    listener_user_id: uuid.UUID
    items: list[str]
    shown_text: str
    shown_language: LangCode
    status: Literal["pending", "confirmed", "unclear", "superseded"]
    responded_at: datetime | None
    created_at: datetime


class TranscriptOut(BaseModel):
    call: CallOut
    segments: list[TranscriptSegmentOut]
    readbacks: list[ReadbackOut] = []


class ReadbackRespondRequest(BaseModel):
    response: Literal["confirmed", "unclear"]


class CaptionsShownRequest(BaseModel):
    segment_ids: list[uuid.UUID] = Field(min_length=1, max_length=50)


class CallCueRequest(BaseModel):
    kind: Literal["repeat", "slower", "wait"]


class SegmentCorrectionRequest(BaseModel):
    expected_revision: int
    text: str | None = Field(default=None, max_length=4000)
    flagged: bool | None = None
    reason: str = Field(min_length=1, max_length=500)


# ---------------------------------------------------------------- patient context (staff only)


class RecordFactOut(Model):
    id: uuid.UUID
    fact_key: str
    fact_type: str
    title: str
    content: str
    content_patient_language: str | None
    structured: dict
    source: str
    provenance: Literal["clinician_recorded", "patient_reported"]
    version: int
    effective_date: date
    status: Literal["active", "superseded"]
    synthetic: bool


class AppointmentOut(Model):
    id: uuid.UUID
    kind: str
    starts_at: datetime
    ends_at: datetime
    timezone: str
    clinician: str
    location: str
    status: str
    version: int
    synthetic: bool


class PatientAppointmentOut(BaseModel):
    """Patient-safe appointment view: confirmed bookings plus whether a change is requested but not yet confirmed."""

    id: uuid.UUID
    kind: str
    starts_at: datetime
    ends_at: datetime
    timezone: str
    clinician: str
    location: str
    status: Literal["confirmed", "cancelled"]
    change_requested: bool
    requested_starts_at: datetime | None
    synthetic: bool


class WsTicketOut(BaseModel):
    ticket: str
    url: str


class PreferencesRequest(BaseModel):
    preferred_language: LangCode


class PatientContextOut(BaseModel):
    patient_id: uuid.UUID
    display_name: str
    preferred_language: LangCode
    timezone: str
    reminders_opt_out: bool
    facts: list[RecordFactOut]
    appointments: list[AppointmentOut]
    family_caregivers: list[ClinicFamilyCaregiverOut]
    synthetic: bool = True


class RecordFactUpdateRequest(BaseModel):
    """Supersede a fact with a new clinician-recorded version (demo/admin path)."""

    expected_version: int
    content: str = Field(min_length=1, max_length=2000)
    content_patient_language: str | None = None
    structured: dict | None = None


# ---------------------------------------------------------------- drafts & approvals


class EvidenceRef(BaseModel):
    kind: Literal["record_fact", "message", "segment", "appointment", "action"]
    id: uuid.UUID
    version: int
    label: str
    quote: str | None = None


class DraftOut(Model):
    id: uuid.UUID
    kind: Literal["reply", "summary"]
    conversation_id: uuid.UUID
    call_id: uuid.UUID | None
    question_message_id: uuid.UUID | None
    status: Literal["generating", "needs_review", "approved", "queued", "sent", "rejected", "stale", "failed"]
    revision: int
    staff_language: LangCode
    patient_language: LangCode
    staff_text: str
    patient_text: str
    back_translation: str | None
    consistency: str
    content_hash: str
    evidence: list[EvidenceRef]
    missing_information: list[str]
    review_flags: list[str]
    structured: dict
    generator: str
    prompt_version: str
    failure_reason: str | None
    created_at: datetime
    updated_at: datetime


class CreateReplyDraftRequest(BaseModel):
    question_message_id: uuid.UUID | None = None
    instruction: str | None = Field(default=None, max_length=500, description="Optional staff steer, e.g. 'be brief'")


class CreateSummaryDraftRequest(BaseModel):
    interim: bool = False


class DraftEditRequest(BaseModel):
    expected_revision: int
    staff_text: str | None = Field(default=None, max_length=4000)
    patient_text: str | None = Field(default=None, max_length=4000)
    retranslate: bool = Field(default=True, description="Regenerate patient text from edited staff text")


class ApproveAndSendRequest(BaseModel):
    expected_revision: int
    content_hash: str
    idempotency_key: str = Field(min_length=8, max_length=100)


class ApprovalOut(Model):
    id: uuid.UUID
    kind: str
    entity_id: uuid.UUID
    entity_revision: int
    reviewer_id: uuid.UUID
    reviewer_role: str
    payload_hash: str
    created_at: datetime


class ApproveResult(BaseModel):
    draft: DraftOut
    approval: ApprovalOut
    duplicate: bool = False


class RejectRequest(BaseModel):
    expected_revision: int
    reason: str = Field(min_length=1, max_length=500)


# ---------------------------------------------------------------- appointments & actions


class SlotOut(Model):
    id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    clinician: str
    location: str
    available: bool
    version: int


class CreateActionRequest(BaseModel):
    conversation_id: uuid.UUID
    tool: Literal["book", "reschedule", "cancel"]
    appointment_id: uuid.UUID | None = None
    slot_id: uuid.UUID | None = None
    patient_confirmation_message_id: uuid.UUID | None = None
    staff_attestation: str | None = Field(default=None, max_length=500)


class ActionOut(Model):
    id: uuid.UUID
    conversation_id: uuid.UUID
    tool: str
    arguments: dict
    entity_versions: dict
    patient_confirmation_message_id: uuid.UUID | None
    staff_attestation: str | None
    status: Literal["proposed", "approved", "executing", "succeeded", "failed", "unknown", "rejected"]
    result: dict | None
    version: int
    created_at: datetime


class ApproveActionRequest(BaseModel):
    expected_version: int


# ---------------------------------------------------------------- reminders


class CreateReminderRequest(BaseModel):
    conversation_id: uuid.UUID
    source_kind: Literal["medication_instruction", "appointment"]
    source_id: uuid.UUID
    local_times: list[LocalTime] = Field(min_length=1, max_length=6)
    start_date: date
    end_date: date


class EditReminderRequest(BaseModel):
    expected_revision: int
    staff_text: str | None = Field(default=None, max_length=1000)
    patient_text: str | None = Field(default=None, max_length=1000)
    local_times: list[LocalTime] | None = Field(default=None, min_length=1, max_length=6)
    start_date: date | None = None
    end_date: date | None = None


class ApproveReminderRequest(BaseModel):
    expected_revision: int
    content_hash: str


class ReminderOut(Model):
    id: uuid.UUID
    conversation_id: uuid.UUID
    source_kind: str
    source_id: uuid.UUID
    source_version: int
    staff_text: str
    patient_text: str
    patient_language: LangCode
    timezone: str
    local_times: list[str]
    start_date: date
    end_date: date
    channel: str
    status: str
    status_reason: str | None
    revision: int
    content_hash: str
    next_due_at: datetime | None
    occurrences: list[dict] = []


# ---------------------------------------------------------------- Amendment B: insights, suggestions, offers


class InsightsOut(BaseModel):
    """Staff-only rolling working notes (English). Never sent to patients; no approval needed."""

    conversation_id: uuid.UUID
    call_id: uuid.UUID | None = None
    summary: str = ""
    key_points: list[str] = []
    follow_ups: list[str] = []
    concerns: list[str] = []
    source_counts: dict[str, int] = {}
    status: Literal["empty", "ready", "failed"] = "empty"
    generator: str = ""
    revision: int = 0
    updated_at: datetime | None = None


class SuggestionPreference(BaseModel):
    """Preferred window extracted from the conversation (all optional)."""

    date_from: date | None = None
    date_to: date | None = None
    weekdays: list[int] = []  # 0 = Monday .. 6 = Sunday
    part_of_day: Literal["morning", "afternoon", "evening"] | None = None
    time: str | None = None  # local HH:MM if a specific time was asked for
    text: str = ""  # short English description, e.g. "Thursday afternoon"


class ReminderPlanItem(BaseModel):
    """One follow-up reminder bound by the staff tap; activated automatically when the patient accepts."""

    local_date: date
    local_time: str
    timezone: str
    staff_text: str
    patient_text: str
    patient_language: LangCode


SuggestionStatus = Literal["pending", "offered", "accepted", "booked", "declined", "failed", "dismissed", "expired"]


class SuggestionOut(BaseModel):
    """Staff-only. Kiro's proactive appointment suggestion; one tap sends the offer to the patient."""

    id: uuid.UUID
    conversation_id: uuid.UUID
    kind: Literal["appointment"]
    status: SuggestionStatus
    revision: int
    tool: Literal["book", "reschedule", "cancel"]
    appointment_id: uuid.UUID | None
    appointment_kind: str | None = None
    appointment_version: int | None
    slot_id: uuid.UUID | None
    starts_at: datetime | None
    ends_at: datetime | None
    timezone: str
    clinician: str | None
    location: str | None
    previous_starts_at: datetime | None
    preference: SuggestionPreference
    matches_preference: bool
    rationale: str
    trigger_quote: str | None
    trigger_source: Literal["chat", "call", "companion", "family_companion", "staff"]
    requested_by: Literal["patient", "staff"]
    evidence: list[dict] = []
    newer_request: dict | None = None
    offer_text: str | None
    offer_text_en: str | None
    reminder_plan: list[ReminderPlanItem] = []
    failure_reason: str | None
    supersedes_id: uuid.UUID | None
    action_id: uuid.UUID | None
    offer_message_id: uuid.UUID | None
    sent_by: PersonRef | None = None
    sent_at: datetime | None
    responded_at: datetime | None
    closed_at: datetime | None
    generator: str
    created_at: datetime
    updated_at: datetime
    alternatives: list[SlotOut] = []  # a few other free slots matching the preference (for "change time")


class SendSuggestionRequest(BaseModel):
    expected_revision: int
    slot_id: uuid.UUID | None = Field(default=None, description="Optional: offer a different free slot instead")


class DismissSuggestionRequest(BaseModel):
    expected_revision: int | None = None


class CreateSuggestionRequest(BaseModel):
    """Staff-created suggestion from a slot (manual path, same send/accept flow)."""

    tool: Literal["book", "reschedule", "cancel"]
    appointment_id: uuid.UUID | None = None
    slot_id: uuid.UUID | None = None


OfferStatus = Literal["offered", "accepted", "booked", "declined", "failed", "withdrawn", "expired"]


class OfferOut(BaseModel):
    """Patient-visible offer (exists only after the staff tap). App-authored; no model-written text."""

    id: uuid.UUID
    conversation_id: uuid.UUID
    status: OfferStatus
    tool: Literal["book", "reschedule", "cancel"]
    appointment_kind: str | None
    starts_at: datetime | None
    ends_at: datetime | None
    timezone: str
    clinician: str | None
    location: str | None
    previous_starts_at: datetime | None
    text: str  # the exact offer text in the patient's language
    language: LangCode
    responded_at: datetime | None
    message_id: uuid.UUID | None


class OfferRespondRequest(BaseModel):
    response: Literal["accept", "decline"]
    idempotency_key: str = Field(min_length=8, max_length=100)


class OfferRespondOut(BaseModel):
    offer: OfferOut
    duplicate: bool = False


# ---------------------------------------------------------------- Kiro Companion


class CompanionProfileOut(Model):
    enabled: bool
    checkin_time: str
    nudges_enabled: bool
    memory_enabled: bool
    consented_at: datetime | None
    version: int


class CompanionProfileUpdate(BaseModel):
    enabled: bool | None = None
    acknowledge_ai: bool = Field(default=False, description="Required (true) when turning the companion on")
    checkin_time: LocalTime | None = None
    nudges_enabled: bool | None = None
    memory_enabled: bool | None = None


class CompanionSessionOut(Model):
    family_link_id: uuid.UUID | None = None
    family_agent_id: uuid.UUID | None = None
    caregiver_id: uuid.UUID | None = None
    id: uuid.UUID
    patient_id: uuid.UUID
    conversation_id: uuid.UUID
    mode: Literal["voice", "text"]
    status: Literal["active", "ended"]
    language: LangCode
    voice_status: str
    activity: Literal["idle", "listening", "thinking", "speaking"]
    escalated: bool
    suggest_nurse: bool
    end_reason: str | None
    started_at: datetime
    ended_at: datetime | None
    version: int


class CompanionTurnOut(Model):
    id: uuid.UUID
    session_id: uuid.UUID
    seq: int
    role: Literal["patient", "kiro"]
    text: str
    language: LangCode
    source: Literal["voice", "text", "system"]
    kind: Literal["chat", "opener", "safety", "guarded", "closing", "unavailable"]
    risk_level: Literal["none", "review", "urgent"]
    suggest_nurse: bool
    created_at: datetime


class CheckInOut(Model):
    id: uuid.UUID
    patient_id: uuid.UUID
    local_date: date
    mood: int | None
    sleep: Literal["good", "ok", "poor"] | None
    appetite: Literal["normal", "reduced", "poor"] | None
    pain: Literal["none", "mild", "severe"] | None
    medication: Literal["taken", "not_taken", "unsure"] | None
    highlights: list[str] = []
    status: Literal["in_progress", "confirmed"]
    confirmed_at: datetime | None
    version: int


class CheckInConfirmRequest(BaseModel):
    expected_version: int
    mood: int | None = Field(default=None, ge=1, le=5)
    sleep: Literal["good", "ok", "poor"] | None = None
    appetite: Literal["normal", "reduced", "poor"] | None = None
    pain: Literal["none", "mild", "severe"] | None = None
    medication: Literal["taken", "not_taken", "unsure"] | None = None


class NudgeOut(Model):
    id: uuid.UUID
    kind: str
    local_date: date
    title: str
    body: str
    language: LangCode
    created_at: datetime
    opened_at: datetime | None
    dismissed_at: datetime | None


class CompanionAlertOut(Model):
    id: uuid.UUID
    patient_id: uuid.UUID
    conversation_id: uuid.UUID
    session_id: uuid.UUID | None
    turn_id: uuid.UUID | None
    kind: str
    severity: Literal["urgent", "review"]
    source: Literal["rule", "model", "trend", "patient"]
    detail: str
    status: Literal["open", "acknowledged", "resolved"]
    created_at: datetime
    acknowledged_at: datetime | None
    resolved_at: datetime | None
    version: int
    quote: str | None = None  # the patient's exact words that triggered it (staff only)


class CompanionMemoryOut(Model):
    id: uuid.UUID
    text: str
    created_at: datetime


class CompanionVoiceInfo(BaseModel):
    output_language: LangCode | None = None
    available: bool
    provider_label: str | None
    detail: str


class CompanionHomeOut(BaseModel):
    available: bool
    ai_mode: Literal["mock", "live"]
    voice: CompanionVoiceInfo
    profile: CompanionProfileOut
    today: CheckInOut | None
    streak_days: int
    active_session: CompanionSessionOut | None
    nudges: list[NudgeOut]
    emergency_number: str
    crisis_line: str
    crisis_line_name: str


class StartCompanionRequest(BaseModel):
    family_agent_id: uuid.UUID | None = None
    expected_link_version: int | None = None
    expected_agent_version: int | None = None
    acknowledge_ai: bool = False
    mode: Literal["voice", "text"] = "voice"


class CompanionSessionDetail(BaseModel):
    session: CompanionSessionOut
    turns: list[CompanionTurnOut]
    media: MediaTokenOut | None = None


class CompanionMessageRequest(BaseModel):
    text: NonBlank = Field(min_length=1, max_length=1000)


class CompanionTurnResult(BaseModel):
    patient_turn: CompanionTurnOut
    kiro_turn: CompanionTurnOut
    session: CompanionSessionOut
    checkin: CheckInOut | None


class WellbeingOut(BaseModel):
    patient_id: uuid.UUID
    profile: CompanionProfileOut
    streak_days: int
    checkins: list[CheckInOut]
    alerts: list[CompanionAlertOut]
    sessions: list[CompanionSessionOut]


class AlertTransitionRequest(BaseModel):
    expected_version: int


# ---------------------------------------------------------------- demo / ops


class ClockRequest(BaseModel):
    mode: Literal["real", "offset", "fixed"]
    seconds: float | None = None
    at: datetime | None = None


# ---------------------------------------------------------------- events (WebSocket)


class EventEnvelope(BaseModel):
    event_id: uuid.UUID
    schema_version: Literal[1]
    conversation_id: uuid.UUID
    sequence: int
    type: str
    occurred_at: datetime
    payload: dict


class CallRingingPayload(BaseModel):
    call: CallOut


class CallStateChangedPayload(BaseModel):
    call: CallOut


class TranscriptSegmentUpdatedPayload(BaseModel):
    segment: TranscriptSegmentOut


class TranslationUpdatedPayload(BaseModel):
    source_kind: Literal["segment", "message"]
    source_id: uuid.UUID
    translation: MachineTranslation


class DraftUpdatedPayload(BaseModel):
    draft: DraftOut


class MessageCreatedPayload(BaseModel):
    message: MessageOut


class ActionUpdatedPayload(BaseModel):
    action: ActionOut


class ReminderUpdatedPayload(BaseModel):
    reminder: ReminderOut


class ServiceStatusChangedPayload(BaseModel):
    scope: Literal["call", "system"]
    call_id: uuid.UUID | None = None
    assist_status: str
    detail: str


class CallbackUpdatedPayload(BaseModel):
    callback: CallbackOut


class ReadbackUpdatedPayload(BaseModel):
    readback: ReadbackOut


class CaptionsShownPayload(BaseModel):
    call_id: uuid.UUID
    segment_ids: list[uuid.UUID]
    viewer_id: uuid.UUID


class CallCuePayload(BaseModel):
    call_id: uuid.UUID
    kind: Literal["repeat", "slower", "wait"]
    from_user_id: uuid.UUID
    from_role: str
    at: datetime


class CompanionSessionUpdatedPayload(BaseModel):
    session: CompanionSessionOut


class CompanionTurnPayload(BaseModel):
    turn: CompanionTurnOut


class CheckinUpdatedPayload(BaseModel):
    checkin: CheckInOut


class NudgeCreatedPayload(BaseModel):
    nudge: NudgeOut


class CompanionAlertUpdatedPayload(BaseModel):
    alert: CompanionAlertOut


class InsightsUpdatedPayload(BaseModel):
    insights: InsightsOut


class SuggestionUpdatedPayload(BaseModel):
    suggestion: SuggestionOut


class OfferUpdatedPayload(BaseModel):
    offer: OfferOut


class FamilySharingUpdatedPayload(BaseModel):
    """Staff refetch the current assignment-scoped patient context on receipt."""

    model_config = ConfigDict(extra="forbid")


class EventSchemas(BaseModel):
    """Exposed in OpenAPI purely so clients get generated payload types."""

    envelope: EventEnvelope
    call_ringing: CallRingingPayload
    call_state_changed: CallStateChangedPayload
    transcript_segment_updated: TranscriptSegmentUpdatedPayload
    translation_updated: TranslationUpdatedPayload
    draft_updated: DraftUpdatedPayload
    message_created: MessageCreatedPayload
    action_updated: ActionUpdatedPayload
    reminder_updated: ReminderUpdatedPayload
    service_status_changed: ServiceStatusChangedPayload
    callback_updated: CallbackUpdatedPayload
    readback_updated: ReadbackUpdatedPayload
    captions_shown: CaptionsShownPayload
    call_cue: CallCuePayload
    companion_session_updated: CompanionSessionUpdatedPayload
    companion_turn: CompanionTurnPayload
    checkin_updated: CheckinUpdatedPayload
    nudge_created: NudgeCreatedPayload
    companion_alert_updated: CompanionAlertUpdatedPayload
    insights_updated: InsightsUpdatedPayload
    suggestion_updated: SuggestionUpdatedPayload
    offer_updated: OfferUpdatedPayload
    family_sharing_updated: FamilySharingUpdatedPayload


EVENT_TYPES = Literal[
    "call.ringing",
    "call.state.changed",
    "transcript.segment.updated",
    "translation.updated",
    "draft.updated",
    "message.created",
    "action.updated",
    "reminder.updated",
    "service.status.changed",
    "callback.updated",
    "readback.updated",
    "captions.shown",
    "call.cue",
    "companion.session.updated",
    "companion.turn",
    "checkin.updated",
    "nudge.created",
    "companion.alert.updated",
    "insights.updated",
    "suggestion.updated",
    "offer.updated",
    "family.sharing.updated",
]

AnyPayload = Union[  # noqa: UP007
    CallRingingPayload,
    CallStateChangedPayload,
    TranscriptSegmentUpdatedPayload,
    TranslationUpdatedPayload,
    DraftUpdatedPayload,
    MessageCreatedPayload,
    ActionUpdatedPayload,
    ReminderUpdatedPayload,
    ServiceStatusChangedPayload,
]


MessageOut.model_rebuild()
MessagePage.model_rebuild()
MessageCreatedPayload.model_rebuild()


# ---------------------------------------------------------------- Family (dedicated caregiver contracts)
class FamilyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CaregiverSignup(FamilyInput):
    display_name: NonBlank = Field(max_length=100)
    email: str = Field(min_length=3, max_length=200, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
    password: str = Field(min_length=8, max_length=128)


class FamilyGrants(FamilyInput):
    summaries: bool = False
    transcripts: bool = False
    checkins: bool = False
    appointments: bool = False
    instructions: bool = False


class ClinicFamilyCaregiverOut(BaseModel):
    display_name: str
    grants: FamilyGrants


PatientContextOut.model_rebuild()


class FamilyVersion(FamilyInput):
    expected_version: int = Field(ge=1)


class FamilyGrantUpdate(FamilyVersion):
    grants: FamilyGrants


class FamilyLinkOut(Model):
    id: uuid.UUID
    patient_name: str
    caregiver_name: str
    caregiver_email: str | None = None
    status: Literal["pending", "active", "revoked"]
    grants: FamilyGrants
    version: int


class FamilyAgentOut(Model):
    id: uuid.UUID
    link_id: uuid.UUID
    name: str
    caregiver_name: str
    enabled: bool
    version: int


class FamilyInvitationOut(Model):
    id: uuid.UUID
    expires_at: datetime


class FamilyInvitationCode(FamilyInvitationOut):
    code: str


class FamilyAccept(FamilyInput):
    code: NonBlank = Field(max_length=100)


class FamilyReviewEntry(Model):
    session_id: uuid.UUID
    link_id: uuid.UUID
    agent_name: str
    caregiver_name: str
    ended_at: datetime
    recap_shared: bool
    transcript_shared: bool


class FamilyReviewPage(Model):
    sessions: list[FamilyReviewEntry]
    next_before: uuid.UUID | None


class FamilyHomeOut(Model):
    links: list[FamilyLinkOut]
    agents: list[FamilyAgentOut]
    invitations: list[FamilyInvitationOut]
    reviewable_sessions: list[FamilyReviewEntry]
    reviewable_sessions_next: uuid.UUID | None


class FamilyAgentCreate(FamilyInput):
    name: NonBlank = Field(max_length=80)


class FamilyAgentUpdate(FamilyVersion):
    name: NonBlank | None = Field(default=None, max_length=80)
    enabled: bool | None = None


class FamilyRecapOut(Model):
    session_id: uuid.UUID
    text: str
    shared_at: datetime


class FamilyTurnOut(Model):
    role: Literal["patient", "kiro"]
    text: str


class FamilyTranscriptOut(Model):
    session_id: uuid.UUID
    ended_at: datetime
    turns: list[FamilyTurnOut]


class FamilyCheckInOut(Model):
    local_date: date
    values: dict[str, str | int]


class FamilyAppointmentOut(Model):
    id: uuid.UUID
    kind: str
    starts_at: datetime
    ends_at: datetime
    timezone: str
    clinician: str
    location: str
    status: str


class FamilyInstructionOut(Model):
    id: uuid.UUID
    title: str
    text: str
    version: int


class FamilySharedOut(Model):
    recaps: list[FamilyRecapOut] = Field(default_factory=list)
    transcripts: list[FamilyTranscriptOut] = Field(default_factory=list)
    checkins: list[FamilyCheckInOut] = Field(default_factory=list)
    appointments: list[FamilyAppointmentOut] = Field(default_factory=list)
    instructions: list[FamilyInstructionOut] = Field(default_factory=list)


class FamilyReviewOut(Model):
    review_token: str
    transcript: list[FamilyTurnOut]
    session_id: uuid.UUID
    recap: str | None
    can_share_recap: bool
    can_share_transcript: bool
    recap_shared: bool
    transcript_shared: bool


class FamilyRelease(FamilyInput):
    review_token: str = Field(min_length=64, max_length=64)
    share_recap: bool
    share_transcript: bool
