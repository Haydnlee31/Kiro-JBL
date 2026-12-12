"use client";
// Client-side entity cache fed by HTTP snapshots and the event stream.
// Rules: messages are immutable (dedupe by id); calls/actions gate on `version`; segments/drafts/reminders gate on
// `revision` (apply when not older). Translations never overwrite a newer source revision.
import { useSyncExternalStore } from "react";
import type {
  Action,
  Call,
  Callback,
  CheckIn,
  CompanionAlert,
  CompanionSession,
  CompanionTurn,
  Draft,
  EventEnvelope,
  EventPayloads,
  Insights,
  MachineTranslation,
  Message,
  Nudge,
  Offer,
  Readback,
  Reminder,
  Suggestion,
  TranscriptSegment,
} from "@kiro/contracts";

export interface Cue {
  id: string;
  call_id: string;
  kind: "repeat" | "slower" | "wait";
  from_user_id: string;
  at: string;
}

export interface ConvState {
  messages: Record<string, Message>;
  calls: Record<string, Call>;
  segments: Record<string, TranscriptSegment>;
  drafts: Record<string, Draft>;
  actions: Record<string, Action>;
  reminders: Record<string, Reminder>;
  callbacks: Record<string, Callback>;
  /** translations that arrived before their source message/segment revision */
  pendingTr: Record<string, MachineTranslation>;
  assist: Record<string, { status: string; detail: string }>;
  readbacks: Record<string, Readback>;
  cues: Cue[];
  companionSessions: Record<string, CompanionSession>;
  companionTurns: Record<string, CompanionTurn>;
  checkins: Record<string, CheckIn>;
  nudges: Record<string, Nudge>;
  alerts: Record<string, CompanionAlert>;
  /** Amendment B: staff-only proactive suggestions (by id) */
  suggestions: Record<string, Suggestion>;
  /** Amendment B: live offer state (by offer id); fed by MessageOut.offer and `offer.updated` */
  offers: Record<string, Offer>;
  /** Amendment B: staff-only rolling insights (null until loaded) */
  insights: Insights | null;
  /** bumps on every applied change, cheap for effects */
  tick: number;
}

const empty = (): ConvState => ({
  messages: {},
  calls: {},
  segments: {},
  drafts: {},
  actions: {},
  reminders: {},
  callbacks: {},
  pendingTr: {},
  assist: {},
  readbacks: {},
  cues: [],
  companionSessions: {},
  companionTurns: {},
  checkins: {},
  nudges: {},
  alerts: {},
  suggestions: {},
  offers: {},
  insights: null,
  tick: 0,
});

type State = Record<string, ConvState>;

const draftPhase: Record<Draft["status"], number> = {
  generating: 0,
  needs_review: 1,
  approved: 2,
  queued: 3,
  stale: 4,
  failed: 4,
  rejected: 5,
  sent: 5,
};

export class Store {
  private state: State = {};
  private listeners = new Set<() => void>();
  /** Message translations shown to this viewer (patient: their language; staff: English). */
  viewerLanguage = "en";

  subscribe = (l: () => void) => {
    this.listeners.add(l);
    return () => this.listeners.delete(l);
  };
  get = () => this.state;
  conv(id: string): ConvState {
    return this.state[id] ?? EMPTY;
  }

  private mutate(convId: string, fn: (c: ConvState) => ConvState | null) {
    const cur = this.state[convId] ?? empty();
    const next = fn(cur);
    if (!next || next === cur) return;
    this.state = { ...this.state, [convId]: { ...next, tick: cur.tick + 1 } };
    this.listeners.forEach((l) => l());
  }

  // ------------------------------------------------------------------ snapshots
  setMessages(convId: string, items: Message[]) {
    this.mutate(convId, (c) => {
      const messages = { ...c.messages };
      let offers = c.offers;
      for (const m of items) {
        messages[m.id] = mergeMessage(messages[m.id], m, this.viewerLanguage);
        if (m.offer) offers = mergeOffers(offers, m.offer);
      }
      return { ...c, messages, offers };
    });
  }
  upsertMessage(m: Message) {
    this.mutate(m.conversation_id, (c) => {
      let msg = mergeMessage(c.messages[m.id], m, this.viewerLanguage);
      const pend = c.pendingTr[m.id];
      let pendingTr = c.pendingTr;
      if (pend?.target_language === this.viewerLanguage && !msg.translation) {
        msg = { ...msg, translation: pend };
        pendingTr = { ...c.pendingTr };
        delete pendingTr[m.id];
      }
      const offers = m.offer ? mergeOffers(c.offers, m.offer) : c.offers;
      return { ...c, messages: { ...c.messages, [m.id]: msg }, pendingTr, offers };
    });
  }
  upsertCall(call: Call) {
    this.mutate(call.conversation_id, (c) => {
      const prev = c.calls[call.id];
      if (prev && prev.version > call.version) return null;
      return { ...c, calls: { ...c.calls, [call.id]: call } };
    });
  }
  upsertSegment(convId: string, seg: TranscriptSegment) {
    this.mutate(convId, (c) => {
      const prev = c.segments[seg.id];
      if (prev && prev.revision > seg.revision) return null;
      let next = seg;
      // keep a translation only if it matches this exact revision
      const candidates = [seg.translation, prev?.translation, c.pendingTr[seg.id]];
      const tr = candidates.find((t) => t && t.source_revision === seg.revision) ?? null;
      next = { ...seg, translation: tr, shown_to_listener_at: seg.shown_to_listener_at ?? prev?.shown_to_listener_at ?? null };
      return { ...c, segments: { ...c.segments, [seg.id]: next } };
    });
  }
  setSegments(convId: string, segs: TranscriptSegment[]) {
    segs.forEach((s) => this.upsertSegment(convId, s));
  }
  upsertDraft(d: Draft) {
    this.mutate(d.conversation_id, (c) => {
      const prev = c.drafts[d.id];
      if (prev && prev.revision > d.revision) return null;
      if (prev?.revision === d.revision && draftPhase[prev.status] > draftPhase[d.status]) return null;
      return { ...c, drafts: { ...c.drafts, [d.id]: d } };
    });
  }
  upsertAction(a: Action) {
    this.mutate(a.conversation_id, (c) => {
      const prev = c.actions[a.id];
      if (prev && prev.version > a.version) return null;
      return { ...c, actions: { ...c.actions, [a.id]: a } };
    });
  }
  upsertReminder(r: Reminder) {
    this.mutate(r.conversation_id, (c) => {
      const prev = c.reminders[r.id];
      if (prev && prev.revision > r.revision) return null;
      return { ...c, reminders: { ...c.reminders, [r.id]: r } };
    });
  }
  upsertCallback(cb: Callback) {
    this.mutate(cb.conversation_id, (c) => ({ ...c, callbacks: { ...c.callbacks, [cb.id]: cb } }));
  }
  applyTranslation(convId: string, kind: "segment" | "message", sourceId: string, tr: MachineTranslation) {
    this.mutate(convId, (c) => {
      if (kind === "message") {
        if (tr.target_language !== this.viewerLanguage) return null;
        const m = c.messages[sourceId];
        if (!m) return { ...c, pendingTr: { ...c.pendingTr, [sourceId]: tr } };
        if (m.translation && m.translation.source_revision > tr.source_revision) return null;
        return { ...c, messages: { ...c.messages, [sourceId]: { ...m, translation: tr } } };
      }
      const s = c.segments[sourceId];
      if (!s || tr.source_revision > s.revision) return { ...c, pendingTr: { ...c.pendingTr, [sourceId]: tr } };
      if (tr.source_revision < s.revision) return null; // stale translation of an older revision
      return { ...c, segments: { ...c.segments, [sourceId]: { ...s, translation: tr } } };
    });
  }
  upsertReadback(convId: string, r: Readback) {
    this.mutate(convId, (c) => {
      const prev = c.readbacks[r.id];
      if (prev && prev.status !== "pending" && r.status === "pending") return null; // never regress an answer
      return { ...c, readbacks: { ...c.readbacks, [r.id]: r } };
    });
  }
  setReadbacks(convId: string, rs: Readback[]) {
    rs.forEach((r) => this.upsertReadback(convId, r));
  }
  markShown(convId: string, segmentIds: string[], at: string) {
    this.mutate(convId, (c) => {
      const segments = { ...c.segments };
      let changed = false;
      for (const id of segmentIds) {
        const s = segments[id];
        if (s && !s.shown_to_listener_at) {
          segments[id] = { ...s, shown_to_listener_at: at };
          changed = true;
        }
      }
      return changed ? { ...c, segments } : null;
    });
  }
  addCue(convId: string, cue: Cue) {
    this.mutate(convId, (c) => (c.cues.some((x) => x.id === cue.id) ? null : { ...c, cues: [...c.cues.slice(-9), cue] }));
  }
  upsertCompanionSession(convId: string, s: CompanionSession) {
    this.mutate(convId, (c) => {
      const prev = c.companionSessions[s.id];
      if (prev && prev.version > s.version) return null;
      return { ...c, companionSessions: { ...c.companionSessions, [s.id]: s } };
    });
  }
  upsertCompanionTurn(convId: string, t: CompanionTurn) {
    this.mutate(convId, (c) => (c.companionTurns[t.id] ? null : { ...c, companionTurns: { ...c.companionTurns, [t.id]: t } }));
  }
  upsertCheckin(convId: string, x: CheckIn) {
    this.mutate(convId, (c) => {
      const prev = c.checkins[x.id];
      if (prev && prev.version > x.version) return null;
      // same version: keep staff highlights if this copy lacks them
      const merged = prev && prev.version === x.version && !x.highlights?.length ? { ...x, highlights: prev.highlights } : x;
      return { ...c, checkins: { ...c.checkins, [x.id]: merged } };
    });
  }
  upsertNudge(convId: string, n: Nudge) {
    this.mutate(convId, (c) => ({ ...c, nudges: { ...c.nudges, [n.id]: n } }));
  }
  upsertAlert(convId: string, a: CompanionAlert) {
    this.mutate(convId, (c) => {
      const prev = c.alerts[a.id];
      if (prev && prev.version > a.version) return null;
      return { ...c, alerts: { ...c.alerts, [a.id]: a } };
    });
  }
  upsertSuggestion(x: Suggestion) {
    this.mutate(x.conversation_id, (c) => {
      const prev = c.suggestions[x.id];
      if (prev && (prev.revision > x.revision || (prev.revision === x.revision && prev.updated_at > x.updated_at))) return null;
      return { ...c, suggestions: { ...c.suggestions, [x.id]: x } };
    });
  }
  setSuggestions(convId: string, items: Suggestion[]) {
    void convId;
    items.forEach((x) => this.upsertSuggestion(x));
  }
  upsertOffer(o: Offer) {
    this.mutate(o.conversation_id, (c) => {
      const offers = mergeOffers(c.offers, o);
      return offers === c.offers ? null : { ...c, offers };
    });
  }
  setInsights(x: Insights) {
    this.mutate(x.conversation_id, (c) => {
      const prev = c.insights;
      if (prev && prev.revision > x.revision) return null;
      return { ...c, insights: x };
    });
  }
  setAssist(convId: string, callId: string, status: string, detail: string) {
    this.mutate(convId, (c) => ({ ...c, assist: { ...c.assist, [callId]: { status, detail } } }));
  }

  /** Route one event envelope into the cache. */
  apply(ev: EventEnvelope) {
    const t = ev.type as keyof EventPayloads;
    const p = ev.payload as unknown;
    switch (t) {
      case "call.ringing":
      case "call.state.changed":
        this.upsertCall((p as EventPayloads["call.ringing"]).call);
        break;
      case "message.created":
        this.upsertMessage((p as EventPayloads["message.created"]).message);
        break;
      case "transcript.segment.updated":
        this.upsertSegment(ev.conversation_id, (p as EventPayloads["transcript.segment.updated"]).segment);
        break;
      case "translation.updated": {
        const x = p as EventPayloads["translation.updated"];
        this.applyTranslation(ev.conversation_id, x.source_kind, x.source_id, x.translation);
        break;
      }
      case "draft.updated":
        this.upsertDraft((p as EventPayloads["draft.updated"]).draft);
        break;
      case "action.updated":
        this.upsertAction((p as EventPayloads["action.updated"]).action);
        break;
      case "reminder.updated":
        this.upsertReminder((p as EventPayloads["reminder.updated"]).reminder);
        break;
      case "callback.updated":
        this.upsertCallback((p as EventPayloads["callback.updated"]).callback);
        break;
      case "readback.updated":
        this.upsertReadback(ev.conversation_id, (p as EventPayloads["readback.updated"]).readback);
        break;
      case "captions.shown": {
        const x = p as EventPayloads["captions.shown"];
        this.markShown(ev.conversation_id, x.segment_ids, ev.occurred_at);
        break;
      }
      case "call.cue": {
        const x = p as EventPayloads["call.cue"];
        this.addCue(ev.conversation_id, { id: ev.event_id, call_id: x.call_id, kind: x.kind, from_user_id: x.from_user_id, at: ev.occurred_at });
        break;
      }
      case "companion.session.updated":
        this.upsertCompanionSession(ev.conversation_id, (p as EventPayloads["companion.session.updated"]).session);
        break;
      case "companion.turn":
        this.upsertCompanionTurn(ev.conversation_id, (p as EventPayloads["companion.turn"]).turn);
        break;
      case "checkin.updated":
        this.upsertCheckin(ev.conversation_id, (p as EventPayloads["checkin.updated"]).checkin);
        break;
      case "nudge.created":
        this.upsertNudge(ev.conversation_id, (p as EventPayloads["nudge.created"]).nudge);
        break;
      case "companion.alert.updated":
        this.upsertAlert(ev.conversation_id, (p as EventPayloads["companion.alert.updated"]).alert);
        break;
      case "suggestion.updated":
        this.upsertSuggestion((p as EventPayloads["suggestion.updated"]).suggestion);
        break;
      case "offer.updated":
        this.upsertOffer((p as EventPayloads["offer.updated"]).offer);
        break;
      case "insights.updated":
        this.setInsights((p as EventPayloads["insights.updated"]).insights);
        break;
      case "service.status.changed": {
        const x = p as EventPayloads["service.status.changed"];
        if (x.call_id) this.setAssist(ev.conversation_id, x.call_id, x.assist_status, x.detail);
        break;
      }
    }
  }
}

const EMPTY: ConvState = empty();

// Offers have no version: order statuses so an older copy (e.g. a stale `offered` from a message snapshot) never
// regresses a newer outcome. offered < accepted < terminal (booked/declined/failed/withdrawn/expired).
const OFFER_RANK: Record<Offer["status"], number> = {
  offered: 0,
  accepted: 1,
  booked: 2,
  declined: 2,
  failed: 2,
  withdrawn: 2,
  expired: 2,
};
function mergeOffers(offers: Record<string, Offer>, o: Offer): Record<string, Offer> {
  const prev = offers[o.id];
  if (prev && OFFER_RANK[prev.status] > OFFER_RANK[o.status]) return offers;
  if (prev && prev.status === o.status && prev.responded_at === o.responded_at && prev.starts_at === o.starts_at) return offers;
  return { ...offers, [o.id]: o };
}

/** The live offer for a message: the store's copy (event-fed) wins over the snapshot on the message. */
export function offerFor(c: ConvState, m: Message): Offer | null {
  if (!m.offer) return null;
  return c.offers[m.offer.id] ?? m.offer;
}

/** Suggestions newest first, open (pending/offered/accepted) first. */
export function sortedSuggestions(c: ConvState): Suggestion[] {
  const open = (s: Suggestion) => (s.status === "pending" || s.status === "offered" || s.status === "accepted" ? 0 : 1);
  return Object.values(c.suggestions).sort((a, b) => open(a) - open(b) || b.created_at.localeCompare(a.created_at));
}

function mergeMessage(prev: Message | undefined, next: Message, viewerLanguage: string): Message {
  // A snapshot for a new language can arrive while translations for the old one are in flight.
  const previous = prev?.translation?.target_language === viewerLanguage ? prev.translation : null;
  const incoming = next.translation?.target_language === viewerLanguage ? next.translation : null;
  const translation = incoming && (!previous || incoming.source_revision >= previous.source_revision)
    ? incoming
    : previous;
  return { ...next, translation };
}

export function useConv(store: Store, convId: string | null | undefined): ConvState {
  return useSyncExternalStore(
    store.subscribe,
    () => (convId ? store.conv(convId) : EMPTY),
    () => EMPTY,
  );
}

export function sortedMessages(c: ConvState): Message[] {
  return Object.values(c.messages).sort((a, b) => a.created_at.localeCompare(b.created_at));
}

export function sortedSegments(c: ConvState, callId: string | null | undefined): TranscriptSegment[] {
  if (!callId) return [];
  return Object.values(c.segments)
    .filter((s) => s.call_id === callId && s.state !== "suppressed") // echo of the other person: never shown
    .sort((a, b) => a.utterance_seq - b.utterance_seq);
}

export const TERMINAL_CALL = new Set(["ended", "declined", "missed", "cancelled", "failed"]);

export function openCall(c: ConvState): Call | null {
  const open = Object.values(c.calls).filter((x) => !TERMINAL_CALL.has(x.status));
  open.sort((a, b) => b.created_at.localeCompare(a.created_at));
  return open[0] ?? null;
}

/** Latest read-back per segment (for its current revision) for one call. */
export function readbacksBySegment(c: ConvState, callId: string | null | undefined): Record<string, Readback> {
  const out: Record<string, Readback> = {};
  if (!callId) return out;
  for (const r of Object.values(c.readbacks)) {
    if (r.call_id !== callId) continue;
    const prev = out[r.segment_id];
    if (!prev || r.segment_revision > prev.segment_revision) out[r.segment_id] = r;
  }
  return out;
}

export function sessionTurns(c: ConvState, sessionId: string | null | undefined): CompanionTurn[] {
  if (!sessionId) return [];
  return Object.values(c.companionTurns)
    .filter((t) => t.session_id === sessionId)
    .sort((a, b) => a.seq - b.seq);
}
