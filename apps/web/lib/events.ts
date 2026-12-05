"use client";
// Realtime event stream: ticket auth, per-conversation resume cursors, event_id dedupe, backoff reconnect, 20s ping.
// The ping also drives presence on the server (a nurse with no socket is "offline").
import { useEffect, useRef, useState } from "react";
import type { EventEnvelope } from "@kiro/contracts";
import { api, ApiError } from "./api";

export type StreamStatus = "connecting" | "open" | "reconnecting" | "unauthenticated";

export type StreamMessage =
  | { kind: "event"; event: EventEnvelope }
  | { kind: "resync"; conversationId: string }
  | { kind: "reconnected" };

type Listener = (m: StreamMessage) => void;

const PING_MS = 20_000;
const DEDUPE_CAP = 4000;

export class EventStream {
  private ws: WebSocket | null = null;
  private cursors = new Map<string, number>();
  private seen = new Set<string>();
  private seenOrder: string[] = [];
  private listeners = new Set<Listener>();
  private statusListeners = new Set<(s: StreamStatus) => void>();
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private attempt = 0;
  private stopped = false;
  private everOpened = false;
  status: StreamStatus = "connecting";

  /** Register a conversation, resuming after `cursor`. Cursors only move forward. */
  track(conversationId: string, cursor: number) {
    const prev = this.cursors.get(conversationId);
    if (prev === undefined || cursor > prev) this.cursors.set(conversationId, cursor);
    if (prev === undefined && this.ws?.readyState === WebSocket.OPEN) {
      this.send({ type: "subscribe", cursors: { [conversationId]: this.cursors.get(conversationId) } });
    }
  }

  cursor(conversationId: string): number | undefined {
    return this.cursors.get(conversationId);
  }

  on(l: Listener) {
    this.listeners.add(l);
    return () => this.listeners.delete(l);
  }

  onStatus(l: (s: StreamStatus) => void) {
    this.statusListeners.add(l);
    l(this.status);
    return () => this.statusListeners.delete(l);
  }

  start() {
    this.stopped = false;
    void this.connect();
  }

  stop() {
    this.stopped = true;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (this.pingTimer) clearInterval(this.pingTimer);
    this.ws?.close(1000);
    this.ws = null;
  }

  private setStatus(s: StreamStatus) {
    this.status = s;
    this.statusListeners.forEach((l) => l(s));
  }

  private send(obj: unknown) {
    if (this.ws?.readyState === WebSocket.OPEN) this.ws.send(JSON.stringify(obj));
  }

  private async connect() {
    if (this.stopped) return;
    this.setStatus(this.everOpened ? "reconnecting" : "connecting");
    let ticket: { ticket: string; url: string };
    try {
      ticket = await api.ticket();
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        this.setStatus("unauthenticated");
        return;
      }
      this.scheduleRetry();
      return;
    }
    if (this.stopped) return;
    const ws = new WebSocket(`${ticket.url}?ticket=${encodeURIComponent(ticket.ticket)}`);
    this.ws = ws;
    ws.onopen = () => {
      this.attempt = 0;
      const cursors: Record<string, number> = {};
      this.cursors.forEach((v, k) => (cursors[k] = v));
      ws.send(JSON.stringify({ type: "subscribe", cursors }));
      ws.send(JSON.stringify({ type: "ping" }));
      if (this.pingTimer) clearInterval(this.pingTimer);
      this.pingTimer = setInterval(() => this.send({ type: "ping" }), PING_MS);
      const wasOpened = this.everOpened;
      this.everOpened = true;
      this.setStatus("open");
      if (wasOpened) this.emit({ kind: "reconnected" });
    };
    ws.onmessage = (ev) => {
      let msg: { type?: string; conversation_id?: string; event?: EventEnvelope };
      try {
        msg = JSON.parse(String(ev.data));
      } catch {
        return;
      }
      // Frame shape: {"type":"event","event": EventEnvelope}. The envelope's own `type` is the event type.
      if (msg.type === "event" && msg.event?.event_id) {
        const env = msg.event;
        if (this.seen.has(env.event_id)) return;
        this.remember(env.event_id);
        const prev = this.cursors.get(env.conversation_id) ?? 0;
        if (env.sequence > prev) this.cursors.set(env.conversation_id, env.sequence);
        this.emit({ kind: "event", event: env });
      } else if (msg.type === "resync" && msg.conversation_id) {
        this.emit({ kind: "resync", conversationId: msg.conversation_id });
      }
    };
    ws.onclose = (ev) => {
      if (this.pingTimer) clearInterval(this.pingTimer);
      if (this.ws === ws) this.ws = null;
      if (this.stopped) return;
      // 4001 (ticket rejected) also retries: the next ticket request returns 401 if the session is gone.
      void ev;
      this.scheduleRetry();
    };
    ws.onerror = () => {
      /* onclose handles retry */
    };
  }

  private scheduleRetry() {
    if (this.stopped) return;
    this.setStatus(this.everOpened ? "reconnecting" : "connecting");
    const base = Math.min(15_000, 500 * 2 ** this.attempt);
    this.attempt++;
    const delay = base / 2 + Math.random() * (base / 2);
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = setTimeout(() => void this.connect(), delay);
  }

  private remember(id: string) {
    this.seen.add(id);
    this.seenOrder.push(id);
    if (this.seenOrder.length > DEDUPE_CAP) {
      const drop = this.seenOrder.splice(0, this.seenOrder.length - DEDUPE_CAP);
      drop.forEach((d) => this.seen.delete(d));
    }
  }

  private emit(m: StreamMessage) {
    this.listeners.forEach((l) => {
      try {
        l(m);
      } catch (e) {
        console.error("event listener failed", e);
      }
    });
  }
}

/** One stream per page. `onMessage` is kept in a ref so callers can pass inline handlers. */
export function useEventStream(enabled: boolean, onMessage: Listener) {
  const streamRef = useRef<EventStream | null>(null);
  const handlerRef = useRef(onMessage);
  const [status, setStatus] = useState<StreamStatus>("connecting");
  useEffect(() => {
    handlerRef.current = onMessage;
  });
  useEffect(() => {
    if (!enabled) return;
    const s = new EventStream();
    streamRef.current = s;
    const off1 = s.on((m) => handlerRef.current(m));
    const off2 = s.onStatus(setStatus);
    s.start();
    return () => {
      off1();
      off2();
      s.stop();
      streamRef.current = null;
    };
  }, [enabled]);
  return { stream: streamRef, status };
}
