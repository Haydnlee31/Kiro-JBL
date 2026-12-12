"use client";
// Everything the staff call's side panels show, for the conversation the call belongs to (which may not be the one
// open in the console). Live parts come from the store (events keep them fresh); record and wellbeing are fetched once
// per call and refreshed when the stream reconnects.
import { useEffect, useState } from "react";
import type { Conversation, Insights, PatientContext, Suggestion, Wellbeing } from "@kiro/contracts";
import { api } from "@/lib/api";
import { personName } from "@/lib/format";
import { sortedMessages, sortedSuggestions, type ConvState } from "@/lib/store";

export type CallReason = { text: string; original: string | null; originalLanguage: string | null; at: string; source: "callback" | "message" };

export type CallPanelData = {
  canSchedule?: boolean;
  patientName: string;
  ctx: PatientContext | null;
  wellbeing: Wellbeing | null;
  reason: CallReason | null;
  insights: Insights | null;
  suggestions: Suggestion[];
  onSuggestion: (s: Suggestion) => void;
  /** Overridable for the design demo; default is the real API. */
  sendSuggestion?: (s: Suggestion) => Promise<Suggestion>;
  dismissSuggestion?: (s: Suggestion) => Promise<Suggestion>;
};

const RECENT_MS = 3 * 24 * 3600_000;

/** Why the patient is calling: an open call-back request, else their latest message from the last three days. */
export function callReason(c: ConvState): CallReason | null {
  const cb = Object.values(c.callbacks)
    .filter((x) => x.status === "open" && x.note?.trim())
    .sort((a, b) => b.created_at.localeCompare(a.created_at))[0];
  if (cb?.note) return { text: cb.note, original: null, originalLanguage: null, at: cb.created_at, source: "callback" };
  const msg = sortedMessages(c)
    // Typed by the patient: not the canned reply an offer's Accept / Decline button sends for them.
    .filter((m) => m.sender_role === "patient" && m.origin === "human" && (m.card as { type?: string } | null)?.type !== "offer_response")
    .at(-1);
  if (!msg || Date.now() - new Date(msg.created_at).getTime() > RECENT_MS) return null;
  const tr = msg.translation?.status === "ready" && msg.translation.text && msg.translation.target_language !== msg.language ? msg.translation.text : null;
  return {
    text: tr ?? msg.text,
    original: tr ? msg.text : null,
    originalLanguage: tr ? msg.language : null,
    at: msg.created_at,
    source: "message",
  };
}

export function useCallPanelData({
  canSchedule,
  conv,
  convState,
  callId,
  reloadKey,
  onSuggestion,
  onInsights,
  onSuggestions,
}: {
  canSchedule: boolean;
  conv: Conversation | null;
  convState: ConvState | null;
  callId: string | null;
  /** bump to refetch (e.g. after the event stream resyncs) */
  reloadKey: number;
  onSuggestion: (s: Suggestion) => void;
  onInsights: (x: Insights) => void;
  onSuggestions: (convId: string, xs: Suggestion[]) => void;
}): CallPanelData | null {
  const [ctx, setCtx] = useState<PatientContext | null>(null);
  const [wellbeing, setWellbeing] = useState<Wellbeing | null>(null);
  const patientId = conv?.patient_id ?? null;
  const convId = conv?.id ?? null;

  // A new call or patient starts blank; a resync (reloadKey) keeps what is on screen until the fresh copy lands.
  useEffect(() => {
    setCtx(null);
    setWellbeing(null);
  }, [patientId, callId]);

  useEffect(() => {
    if (!patientId || !callId) return;
    let live = true;
    api.patientContext(patientId).then((x) => live && setCtx(x)).catch(() => {});
    api.wellbeing(patientId).then((x) => live && setWellbeing(x)).catch(() => {});
    return () => {
      live = false;
    };
  }, [patientId, callId, reloadKey]);

  // The console loads insights and suggestions only for the conversation on screen; a call can belong to another one.
  useEffect(() => {
    if (!convId || !callId) return;
    let live = true;
    api.insights(convId).then((x) => live && onInsights(x)).catch(() => {});
    if (canSchedule) api.suggestions(convId).then((xs) => live && onSuggestions(convId, xs)).catch(() => {});
    return () => {
      live = false;
    };
  }, [convId, callId, reloadKey, canSchedule]); // eslint-disable-line react-hooks/exhaustive-deps

  if (!conv || !convState) return null;
  // Live check-ins and alerts arrive through the stream: merge them over the fetched snapshot.
  const merged: Wellbeing | null = wellbeing
    ? {
        ...wellbeing,
        checkins: mergeById(wellbeing.checkins, Object.values(convState.checkins)),
        alerts: mergeById(wellbeing.alerts, Object.values(convState.alerts)),
      }
    : null;
  return {
    patientName: personName(conv.patient.display_name),
    ctx,
    wellbeing: merged,
    reason: callReason(convState),
    insights: convState.insights,
    canSchedule,
    suggestions: canSchedule ? sortedSuggestions(convState) : [],
    onSuggestion,
  };
}

function mergeById<T extends { id: string; version: number }>(base: T[], live: T[]): T[] {
  const m = new Map(base.map((x) => [x.id, x]));
  for (const x of live) {
    const prev = m.get(x.id);
    if (!prev || x.version >= prev.version) m.set(x.id, x);
  }
  return [...m.values()];
}
