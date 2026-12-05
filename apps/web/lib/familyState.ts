"use client";
import { useCallback, useEffect, useRef, useState } from "react";
import { api, ApiError } from "./api";
import { familyApi, type FamilyHome } from "./family";

/** Content is always read through the API. The account socket carries no record identifiers or text. */
export function useFamilyHome(enabled: boolean) {
  const [home, setHome] = useState<FamilyHome | null>(null);
  const [error, setError] = useState("");
  const [offline, setOffline] = useState(false);
  const [expired, setExpired] = useState(false);
  const [revision, setRevision] = useState(0);
  const [poll, setPoll] = useState(0);
  const sequence = useRef(0);
  const mounted = useRef(false);
  const refresh = useCallback(async (invalidate = false) => {
    if (!mounted.current || !window.navigator.onLine) return;
    const seq = ++sequence.current;
    if (invalidate) setRevision((n) => n + 1);
    try {
      const value = await familyApi.home();
      if (seq === sequence.current && mounted.current) {
        setHome(value);
        setError("");
        setExpired(false);
      }
    } catch (e) {
      if (seq === sequence.current && mounted.current) {
        setHome(null);
        setExpired(e instanceof ApiError && e.status === 401);
        setError(e instanceof Error ? e.message : "Unable to load family sharing.");
      }
    }
  }, []);
  useEffect(() => {
    if (!enabled) return;
    mounted.current = true;
    let stopped = false;
    let generation = 0;
    let socket: WebSocket | undefined;
    let retry: ReturnType<typeof setTimeout> | undefined;
    let delay = 900;

    function clearVisible(message: string) {
      sequence.current++;
      setHome(null);
      setRevision((n) => n + 1);
      setError(message);
    }
    function planRetry() {
      clearTimeout(retry);
      if (!stopped && navigator.onLine) {
        retry = setTimeout(connect, delay);
        delay = Math.min(15000, delay * 2);
      }
    }
    async function connect() {
      if (stopped || !navigator.onLine) return;
      const attempt = ++generation;
      try {
        const ticket = await api.ticket();
        if (stopped || attempt !== generation) return;
        const url = new URL(ticket.url, window.location.href);
        url.pathname = url.pathname.replace(/\/events\/?$/, "/family/events");
        url.searchParams.set("ticket", ticket.ticket);
        const ws = new WebSocket(url);
        socket = ws;
        ws.onopen = () => { delay = 900; };
        ws.onmessage = (e) => {
          if (stopped || attempt !== generation) return;
          try {
            const { type } = JSON.parse(String(e.data));
            if (type === "invalidate") void refresh(true);
            if (type === "refresh") {
              // Recheck time-based expiry and lost notifications without closing a transcript the user is reading.
              setPoll((n) => n + 1);
              void refresh();
            }
          } catch { /* Ignore unrelated frames. */ }
        };
        ws.onclose = (event) => {
          if (stopped || attempt !== generation) return;
          if (event.code === 4001) {
            clearVisible("Checking your sign-in…");
            void refresh();
          }
          planRetry();
        };
        ws.onerror = () => ws.close();
      } catch {
        if (attempt === generation) planRetry();
      }
    }
    function refreshConnection() {
      clearTimeout(retry);
      generation++;
      socket?.close();
      socket = undefined;
      setOffline(!navigator.onLine);
      if (!navigator.onLine) {
        clearVisible("Reconnect to view family sharing.");
        return;
      }
      void refresh(true);
      void connect();
    }
    function visible() {
      if (!document.hidden) void refresh(true);
    }
    refreshConnection();
    const fallback = setInterval(() => {
      if (navigator.onLine && socket?.readyState !== WebSocket.OPEN) void refresh(true);
    }, 5000);
    window.addEventListener("offline", refreshConnection);
    window.addEventListener("online", refreshConnection);
    document.addEventListener("visibilitychange", visible);
    return () => {
      stopped = true;
      mounted.current = false;
      sequence.current++;
      generation++;
      clearInterval(fallback);
      clearTimeout(retry);
      socket?.close();
      window.removeEventListener("offline", refreshConnection);
      window.removeEventListener("online", refreshConnection);
      document.removeEventListener("visibilitychange", visible);
    };
  }, [enabled, refresh]);
  return { home, error, offline, expired, revision, poll, refresh };
}
