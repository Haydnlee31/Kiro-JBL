// Small typed client for the Kiro API. Types come only from @kiro/contracts (generated from the backend).
import type {
  Action,
  ApiErrorBody,
  CheckIn,
  CompanionAlert,
  CompanionHome,
  CompanionMemory,
  CompanionProfile,
  CompanionSession,
  CompanionSessionDetail,
  CompanionTurnResult,
  Nudge,
  Readback,
  Wellbeing,
  ApproveResult,
  Call,
  Callback,
  Conversation,
  Draft,
  Insights,
  MediaToken,
  Me,
  PracticePair,
  PracticeStart,
  SignInOptions,
  ProviderOptions,
  ProviderSelection,
  Message,
  MessagePage,
  OfferRespondResult,
  PatientAppointmentView,
  PatientContext,
  Reminder,
  ServiceStatus,
  Slot,
  Suggestion,
  Transcript,
  TranscriptSegment,
} from "@kiro/contracts";

const BASE = "/api";

export class ApiError extends Error {
  status: number;
  code: string;
  details: Record<string, unknown>;
  constructor(status: number, code: string, message: string, details: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

let csrfToken = "";
export function setCsrfToken(t: string) {
  csrfToken = t;
}

type SessionIssue = "expired" | "verify";
const sessionListeners = new Set<(issue: SessionIssue) => void>();

export function onSessionIssue(listener: (issue: SessionIssue) => void) {
  sessionListeners.add(listener);
  return () => sessionListeners.delete(listener);
}

export function reportSessionIssue(issue: SessionIssue) {
  sessionListeners.forEach((listener) => listener(issue));
}

export function apiBlob(path: string, body?: unknown) {
  return request<Blob>("POST", path, body, { raw: true });
}

export const SESSION_CHANGE_KEY = "kiro.session-change";

export function notifyOtherTabs() {
  try {
    window.localStorage.setItem(SESSION_CHANGE_KEY, newId());
  } catch {}
}

export async function sessionRequest<T>(path: string, body?: unknown): Promise<T> {
  const data = await request<T>("POST", path, body);
  notifyOtherTabs();
  return data;
}

export async function request<T>(method: string, path: string, body?: unknown, opts: { raw?: boolean } = {}): Promise<T> {
  const token = csrfToken;
  const headers: Record<string, string> = {};
  if (body !== undefined) headers["content-type"] = "application/json";
  if (method !== "GET") headers["x-kiro-csrf"] = token;
  let res: Response;
  try {
    res = await fetch(BASE + path, {
      method,
      headers,
      body: body === undefined ? undefined : JSON.stringify(body),
      credentials: "same-origin",
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "network", "Could not reach the clinic service. Check your connection and try again.");
  }
  if (!res.ok) {
    if (res.status === 401 && token && token === csrfToken) reportSessionIssue("expired");
    let parsed: ApiErrorBody | null = null;
    try {
      parsed = (await res.json()) as ApiErrorBody;
    } catch {
      /* not JSON */
    }
    const e = parsed?.error;
    const { code, message, ...rest } = e ?? { code: `http_${res.status}`, message: "" };
    if (res.status === 403 && code === "csrf_failed" && token && token === csrfToken) reportSessionIssue("verify");
    throw new ApiError(res.status, String(code), String(message || defaultMessage(res.status)), rest);
  }
  if (res.status === 204) return undefined as T;
  if (opts.raw) return (await res.blob()) as T;
  return (await res.json()) as T;
}

function defaultMessage(status: number): string {
  if (status === 401) return "Please sign in again.";
  if (status === 404) return "Not found.";
  if (status === 409) return "Something changed. Refresh and try again.";
  if (status === 422) return "Please check what you entered.";
  return "Something went wrong. Please try again.";
}

export interface ClockInfo {
  mode?: string;
  now?: string;
  [k: string]: unknown;
}

export const api = {
  login: (email: string, password: string) => sessionRequest<Me>("/v1/auth/login", { email, password }),
  signInOptions: () => request<SignInOptions>("GET", "/v1/auth/options"),
  demoLogin: (email: string) => sessionRequest<Me>("/v1/auth/demo", { email }),
  startPractice: (input: PracticeStart) => sessionRequest<Me>("/v1/auth/practice", input),
  joinPractice: (code: string) => sessionRequest<Me>("/v1/auth/practice/join", { code }),
  switchPractice: () => sessionRequest<Me>("/v1/auth/practice/switch", {}),
  pairPractice: () => request<PracticePair>("POST", "/v1/auth/practice/pair", {}),
  logout: () => sessionRequest<{ ok: boolean }>("/v1/auth/logout"),
  me: () => request<Me>("GET", "/v1/me"),
  setPreferredLanguage: (preferred_language: string) =>
    request<Me>("PATCH", "/v1/me/preferences", { preferred_language }),
  status: () => request<ServiceStatus>("GET", "/v1/status"),
  providerOptions: () => request<ProviderOptions>("GET", "/v1/settings/ai-provider"),
  selectProvider: (provider: ProviderSelection["provider"]) =>
    request<ProviderOptions>("PATCH", "/v1/settings/ai-provider", { provider }),
  ticket: () => request<{ ticket: string; url: string }>("POST", "/v1/events/ticket"),

  conversations: () => request<Conversation[]>("GET", "/v1/conversations"),
  conversation: (id: string) => request<Conversation>("GET", `/v1/conversations/${id}`),
  messages: (id: string, before?: string) =>
    request<MessagePage>("GET", `/v1/conversations/${id}/messages?limit=100${before ? `&before=${encodeURIComponent(before)}` : ""}`),
  sendMessage: (id: string, text: string, language: string | null, clientId: string) =>
    request<Message>("POST", `/v1/conversations/${id}/messages`, { text, language, client_id: clientId }),
  speech: (messageId: string) => request<Blob>("POST", `/v1/messages/${messageId}/speech`, undefined, { raw: true }),

  callbacks: (id: string) => request<Callback[]>("GET", `/v1/conversations/${id}/callbacks`),
  requestCallback: (id: string, kind: "callback" | "message", callId?: string | null, note?: string) =>
    request<Callback>("POST", `/v1/conversations/${id}/callbacks`, { kind, call_id: callId ?? null, note: note ?? null }),
  completeCallback: (cbId: string) => request<Callback>("POST", `/v1/callbacks/${cbId}/done`),

  calls: (convId: string) => request<Call[]>("GET", `/v1/conversations/${convId}/calls`),
  call: (callId: string) => request<Call>("GET", `/v1/calls/${callId}`),
  startCall: (convId: string, patientLanguage?: string | null) =>
    request<Call>("POST", `/v1/conversations/${convId}/calls`, { patient_language: patientLanguage ?? null }),
  acceptCall: (callId: string, expectedVersion: number) =>
    request<Call>("POST", `/v1/calls/${callId}/accept`, { expected_version: expectedVersion }),
  declineCall: (callId: string, expectedVersion: number) =>
    request<Call>("POST", `/v1/calls/${callId}/decline`, { expected_version: expectedVersion }),
  cancelCall: (callId: string) => request<Call>("POST", `/v1/calls/${callId}/cancel`),
  endCall: (callId: string) => request<Call>("POST", `/v1/calls/${callId}/end`),
  mediaToken: (callId: string) => request<MediaToken>("POST", `/v1/calls/${callId}/media-token`),
  consent: (callId: string, consent: boolean) =>
    request<Call>("POST", `/v1/calls/${callId}/transcription-consent`, { consent }),
  transcript: (callId: string) => request<Transcript>("GET", `/v1/calls/${callId}/transcript`),
  correctSegment: (segId: string, body: { expected_revision: number; text?: string | null; flagged?: boolean | null; reason: string }) =>
    request<TranscriptSegment>("PATCH", `/v1/transcript-segments/${segId}`, body),

  patientContext: (patientId: string) => request<PatientContext>("GET", `/v1/patients/${patientId}/context`),

  drafts: (convId: string) => request<Draft[]>("GET", `/v1/conversations/${convId}/drafts`),
  createDraft: (convId: string, questionMessageId?: string | null, instruction?: string | null) =>
    request<Draft>("POST", `/v1/conversations/${convId}/drafts`, {
      question_message_id: questionMessageId ?? null,
      instruction: instruction ?? null,
    }),
  createSummary: (callId: string, interim: boolean) =>
    request<Draft>("POST", `/v1/calls/${callId}/summary-drafts`, { interim }),
  draft: (id: string) => request<Draft>("GET", `/v1/drafts/${id}`),
  editDraft: (id: string, body: { expected_revision: number; staff_text?: string | null; patient_text?: string | null; retranslate?: boolean }) =>
    request<Draft>("PATCH", `/v1/drafts/${id}`, body),
  approveDraft: (id: string, expectedRevision: number, contentHash: string, idempotencyKey: string) =>
    request<ApproveResult>("POST", `/v1/drafts/${id}/approve-and-send`, {
      expected_revision: expectedRevision,
      content_hash: contentHash,
      idempotency_key: idempotencyKey,
    }),
  rejectDraft: (id: string, expectedRevision: number, reason: string) =>
    request<Draft>("POST", `/v1/drafts/${id}/reject`, { expected_revision: expectedRevision, reason }),

  availability: (convId: string) => request<Slot[]>("GET", `/v1/appointments/availability?conversation_id=${convId}`),
  appointments: (convId: string) => request<PatientAppointmentView[]>("GET", `/v1/conversations/${convId}/appointments`),
  actions: (convId: string) => request<Action[]>("GET", `/v1/conversations/${convId}/action-proposals`),
  createAction: (body: {
    conversation_id: string;
    tool: "book" | "reschedule" | "cancel";
    appointment_id?: string | null;
    slot_id?: string | null;
    patient_confirmation_message_id?: string | null;
    staff_attestation?: string | null;
  }) => request<Action>("POST", `/v1/action-proposals`, body),
  approveAction: (id: string, expectedVersion: number) =>
    request<Action>("POST", `/v1/action-proposals/${id}/approve-and-execute`, { expected_version: expectedVersion }),
  reconcileAction: (id: string) => request<Action>("POST", `/v1/action-proposals/${id}/reconcile`),
  rejectAction: (id: string) => request<Action>("POST", `/v1/action-proposals/${id}/reject`),

  reminders: (convId: string) => request<Reminder[]>("GET", `/v1/conversations/${convId}/reminder-schedules`),
  createReminder: (body: {
    conversation_id: string;
    source_kind: "medication_instruction" | "appointment";
    source_id: string;
    local_times: string[];
    start_date: string;
    end_date: string;
  }) => request<Reminder>("POST", `/v1/reminder-schedules`, body),
  editReminder: (id: string, body: {
    expected_revision: number;
    staff_text?: string | null;
    patient_text?: string | null;
    local_times?: string[] | null;
    start_date?: string | null;
    end_date?: string | null;
  }) => request<Reminder>("PATCH", `/v1/reminder-schedules/${id}`, body),
  approveReminder: (id: string, expectedRevision: number, contentHash: string) =>
    request<Reminder>("POST", `/v1/reminder-schedules/${id}/approve`, { expected_revision: expectedRevision, content_hash: contentHash }),
  cancelReminder: (id: string) => request<Reminder>("POST", `/v1/reminder-schedules/${id}/cancel`),
  stopReminder: (id: string) => request<Reminder>("POST", `/v1/reminder-schedules/${id}/stop`),

  respondReadback: (id: string, response: "confirmed" | "unclear") =>
    request<Readback>("POST", `/v1/readbacks/${id}/respond`, { response }),
  captionsShown: (callId: string, segmentIds: string[]) =>
    request<{ marked: number }>("POST", `/v1/calls/${callId}/captions-shown`, { segment_ids: segmentIds }),
  sendCue: (callId: string, kind: "repeat" | "slower" | "wait") => request<{ ok: boolean }>("POST", `/v1/calls/${callId}/cues`, { kind }),

  companion: () => request<CompanionHome>("GET", "/v1/companion"),
  updateCompanionProfile: (body: {
    enabled?: boolean;
    acknowledge_ai?: boolean;
    checkin_time?: string;
    nudges_enabled?: boolean;
    memory_enabled?: boolean;
  }) => request<CompanionProfile>("PATCH", "/v1/companion/profile", body),
  startCompanion: (mode: "voice" | "text") => request<CompanionSessionDetail>("POST", "/v1/companion/sessions", { mode }),
  companionSession: (id: string) => request<CompanionSessionDetail>("GET", `/v1/companion/sessions/${id}`),
  companionMediaToken: (id: string) => request<MediaToken>("POST", `/v1/companion/sessions/${id}/media-token`),
  sayToCompanion: (id: string, text: string) =>
    request<CompanionTurnResult>("POST", `/v1/companion/sessions/${id}/messages`, { text }),
  endCompanion: (id: string) => request<CompanionSession>("POST", `/v1/companion/sessions/${id}/end`),
  todayCheckin: () => request<CheckIn>("POST", "/v1/checkins/today"),
  confirmCheckin: (id: string, body: { expected_version: number; mood?: number | null; sleep?: string | null; appetite?: string | null; pain?: string | null; medication?: string | null }) =>
    request<CheckIn>("POST", `/v1/checkins/${id}/confirm`, body),
  nudgeAction: (id: string, action: "open" | "dismiss") => request<Nudge>("POST", `/v1/nudges/${id}/${action}`),
  memories: () => request<CompanionMemory[]>("GET", "/v1/companion/memories"),
  forgetMemory: (id: string) => request<{ ok: boolean }>("DELETE", `/v1/companion/memories/${id}`),
  wellbeing: (patientId: string) => request<Wellbeing>("GET", `/v1/patients/${patientId}/wellbeing`),
  alertAction: (id: string, action: "acknowledge" | "resolve", expectedVersion: number) =>
    request<CompanionAlert>("POST", `/v1/companion-alerts/${id}/${action}`, { expected_version: expectedVersion }),

  // ---- Amendment B: interpreter, insights, proactive suggestions, offers
  setInterpreter: (callId: string, enabled: boolean) => request<Call>("POST", `/v1/calls/${callId}/interpreter`, { enabled }),
  insights: (convId: string) => request<Insights>("GET", `/v1/conversations/${convId}/insights`),
  suggestions: (convId: string) => request<Suggestion[]>("GET", `/v1/conversations/${convId}/suggestions`),
  sendSuggestion: (id: string, expectedRevision: number, slotId?: string | null) =>
    request<Suggestion>("POST", `/v1/suggestions/${id}/send`, { expected_revision: expectedRevision, slot_id: slotId ?? null }),
  dismissSuggestion: (id: string, expectedRevision?: number | null) =>
    request<Suggestion>("POST", `/v1/suggestions/${id}/dismiss`, { expected_revision: expectedRevision ?? null }),
  createSuggestion: (convId: string, body: { tool: "book" | "reschedule" | "cancel"; appointment_id?: string | null; slot_id?: string | null }) =>
    request<Suggestion>("POST", `/v1/conversations/${convId}/suggestions`, body),
  /** Patient only: accept/decline an offer. Reuse the same idempotency key when retrying the same tap. */
  respondOffer: (offerId: string, response: "accept" | "decline", idempotencyKey: string) =>
    request<OfferRespondResult>("POST", `/v1/offers/${offerId}/respond`, { response, idempotency_key: idempotencyKey }),
  demoClock: (body: { mode: "real" | "offset" | "fixed"; seconds?: number | null; at?: string | null }) =>
    request<ClockInfo>("POST", `/v1/demo/clock`, body),
  faults: () => request<Record<string, boolean>>("GET", `/v1/demo/faults`),
  setFaults: (f: { asr: boolean }) => request<Record<string, boolean>>("POST", `/v1/demo/faults`, f),
  /** Demo only: clears Kiro's memories and summaries and closes waiting suggestions, clinic-wide. */
  resetKiroMemory: () => request<{ memories: number; summaries: number; suggestions: number }>("POST", `/v1/demo/reset-kiro-memory`),
  runScheduler: () =>
    request<{ occurrences_processed: number; dispatched: number; nudges?: number; trend_alerts?: number }>("POST", `/v1/demo/run-scheduler`),
};

/**
 * Accept with compare-and-swap. If the version moved only because the caller's media joined while ringing
 * (LiveKit webhook bumps `version`), re-read and retry once while the call is still ringing. Any real state change
 * (answered elsewhere, cancelled, missed) still fails.
 */
export async function acceptRinging(call: Call): Promise<Call> {
  try {
    return await api.acceptCall(call.id, call.version);
  } catch (e) {
    if (!(e instanceof ApiError) || e.status !== 409) throw e;
    const fresh = await api.call(call.id);
    if (fresh.status !== "ringing") throw e;
    return api.acceptCall(fresh.id, fresh.version);
  }
}

export function newId(): string {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) return crypto.randomUUID();
  return `${Date.now()}-${Math.random().toString(16).slice(2)}`;
}
