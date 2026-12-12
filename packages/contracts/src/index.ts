// Generated API types live in api.d.ts (run `pnpm contracts`). Do not hand-edit them.
import type { components } from "./api";

type C = components["schemas"];
export type Me = C["Me"];
export type SignInOptions = C["SignInOptions"];
export type PracticeStart = C["PracticeStart"];
export type PracticePair = C["PracticePair"];
export type ProviderOptions = C["ProviderOptions"];
export type ProviderSelection = C["ProviderSelection"];
export type ServiceStatus = C["ServiceStatus"];
export type LanguageCapability = C["LanguageCapability"];
export type Conversation = C["ConversationOut"];
export type Message = C["MessageOut"];
export type MessagePage = C["MessagePage"];
export type MachineTranslation = C["MachineTranslation"];
export type Call = C["CallOut"];
export type MediaToken = C["MediaTokenOut"];
export type TranscriptSegment = C["TranscriptSegmentOut"];
export type Transcript = C["TranscriptOut"];
export type PatientContext = C["PatientContextOut"];
export type RecordFact = C["RecordFactOut"];
export type Appointment = C["AppointmentOut"];
export type Draft = C["DraftOut"];
export type EvidenceRef = C["EvidenceRef"];
export type ApproveResult = C["ApproveResult"];
export type Slot = C["SlotOut"];
export type Action = C["ActionOut"];
export type Reminder = C["ReminderOut"];
export type Callback = C["CallbackOut"];
export type PersonRef = C["PersonRef"];
export type EventEnvelope = C["EventEnvelope"];
export type Readback = C["ReadbackOut"];
export type CompanionProfile = C["CompanionProfileOut"];
export type CompanionSession = C["CompanionSessionOut"];
export type CompanionTurn = C["CompanionTurnOut"];
export type CompanionSessionDetail = C["CompanionSessionDetail"];
export type CompanionTurnResult = C["CompanionTurnResult"];
export type CompanionHome = C["CompanionHomeOut"];
export type CompanionAlert = C["CompanionAlertOut"];
export type CompanionMemory = C["CompanionMemoryOut"];
export type CheckIn = C["CheckInOut"];
export type Nudge = C["NudgeOut"];
export type Wellbeing = C["WellbeingOut"];
// Amendment B
export type Insights = C["InsightsOut"];
export type Suggestion = C["SuggestionOut"];
export type SuggestionPreference = C["SuggestionPreference"];
export type ReminderPlanItem = C["ReminderPlanItem"];
export type Offer = C["OfferOut"];
export type OfferRespondResult = C["OfferRespondOut"];

export type EventType =
  | "call.ringing"
  | "call.state.changed"
  | "transcript.segment.updated"
  | "translation.updated"
  | "draft.updated"
  | "message.created"
  | "action.updated"
  | "reminder.updated"
  | "service.status.changed"
  | "callback.updated"
  | "readback.updated"
  | "captions.shown"
  | "call.cue"
  | "companion.session.updated"
  | "family.sharing.updated"
  | "companion.turn"
  | "checkin.updated"
  | "nudge.created"
  | "companion.alert.updated"
  | "insights.updated"
  | "suggestion.updated"
  | "offer.updated";

export interface EventPayloads {
  "call.ringing": C["CallRingingPayload"];
  "call.state.changed": C["CallStateChangedPayload"];
  "transcript.segment.updated": C["TranscriptSegmentUpdatedPayload"];
  "translation.updated": C["TranslationUpdatedPayload"];
  "draft.updated": C["DraftUpdatedPayload"];
  "message.created": C["MessageCreatedPayload"];
  "action.updated": C["ActionUpdatedPayload"];
  "reminder.updated": C["ReminderUpdatedPayload"];
  "service.status.changed": C["ServiceStatusChangedPayload"];
  "callback.updated": C["CallbackUpdatedPayload"];
  "readback.updated": C["ReadbackUpdatedPayload"];
  "captions.shown": C["CaptionsShownPayload"];
  "call.cue": C["CallCuePayload"];
  "companion.session.updated": C["CompanionSessionUpdatedPayload"];
  "family.sharing.updated": C["FamilySharingUpdatedPayload"];
  "companion.turn": C["CompanionTurnPayload"];
  "checkin.updated": C["CheckinUpdatedPayload"];
  "nudge.created": C["NudgeCreatedPayload"];
  "companion.alert.updated": C["CompanionAlertUpdatedPayload"];
  "insights.updated": C["InsightsUpdatedPayload"];
  "suggestion.updated": C["SuggestionUpdatedPayload"];
  "offer.updated": C["OfferUpdatedPayload"];
}

export type PatientAppointmentView = C["PatientAppointmentOut"];
export type WsTicket = C["WsTicketOut"];

export interface ApiErrorBody {
  error: { code: string; message: string; [k: string]: unknown };
}

// Reference the generated schema directly for the family workspace and its consent forms.
export type ApiSchema<Name extends keyof C> = C[Name];
