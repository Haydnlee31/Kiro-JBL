"use client";
import { useRouter } from "next/navigation";
import { type ComponentType, useCallback, useEffect, useRef, useState } from "react";
import type { Me } from "@kiro/contracts";
import { api, ApiError, notifyOtherTabs, onSessionIssue, SESSION_CHANGE_KEY, setCsrfToken } from "./api";
import { Notice, Spinner, useToast } from "@/components/ui";

export const isStaffRole = (role: string) => role === "nurse" || role === "doctor";

export function homeForRole(role: Me["role"]) {
  if (isStaffRole(role)) return "/nurse";
  if (role === "caregiver") return "/caregiver";
  return role === "patient" ? "/patient" : "/login";
}

function browserMarker() {
  try { return window.localStorage.getItem(SESSION_CHANGE_KEY); }
  catch { return null; }
}

function sameAccount(current: Me, previous: Me | null) {
  return current.id === previous?.id && current.csrf_token === previous.csrf_token &&
    current.role === previous.role && current.patient_id === previous.patient_id &&
    current.capabilities.length === previous.capabilities.length &&
    current.capabilities.every((capability) => previous.capabilities.includes(capability));
}

export function useBrowserAccount(me: Me | null, enabled: boolean, keepLocation = false, clear?: (account: null) => void) {
  const leaving = useRef(false);
  const leave = useCallback((path = "/") => {
    if (leaving.current) return;
    leaving.current = true;
    document.documentElement.hidden = true;
    setCsrfToken("");
    clear?.(null);
    if (keepLocation) window.location.reload();
    else window.location.replace(path);
  }, [clear, keepLocation]);

  useEffect(() => {
    if (!enabled) return;
    let active = true;
    let checking = false;
    let verifyingIssue = false;
    let suspended = false;
    const marker = browserMarker();
    const deadline = me?.session_expires_at ?? me?.practice_expires_at;
    const expires = deadline && !keepLocation ? Date.parse(deadline) : NaN;
    let expiryTimer: number | undefined;
    function checkExpiry() {
      if (!Number.isFinite(expires)) return;
      const remaining = expires - Date.now();
      if (remaining <= 0) leave("/login");
      else expiryTimer = window.setTimeout(checkExpiry, Math.min(remaining, 2_147_483_647));
    }
    checkExpiry();
    function replaced(event: StorageEvent) {
      if (event.key === SESSION_CHANGE_KEY && event.newValue !== marker) leave();
    }
    function checkMarker() {
      if (browserMarker() !== marker) leave();
      else if (expires <= Date.now()) leave("/login");
    }
    async function verify(lock = false) {
      if (leaving.current || verifyingIssue || (checking && !lock)) return;
      checking = true;
      if (lock) {
        verifyingIssue = true;
        document.documentElement.hidden = true;
      }
      try {
        const current = await api.me();
        if (active && !sameAccount(current, me)) leave();
      } catch (error) {
        if (active && me && (lock || (error instanceof ApiError && error.status === 401))) leave("/login");
      } finally {
        checking = false;
        if (lock) {
          verifyingIssue = false;
          if (active && !suspended && !leaving.current) document.documentElement.hidden = false;
        }
      }
    }
    function foreground() {
      if (document.hidden) return;
      checkMarker();
      void verify();
    }
    function hide(event: PageTransitionEvent) {
      if (!event.persisted) return;
      suspended = true;
      document.documentElement.hidden = true;
    }
    function restored(event: PageTransitionEvent) {
      if (event.persisted) leave();
    }
    const unsubscribe = onSessionIssue((issue) => {
      if (!me || leaving.current) return;
      if (browserMarker() !== marker) return leave();
      if (issue === "verify") return void verify(true);
      notifyOtherTabs();
      leave("/login");
    });
    window.addEventListener("storage", replaced);
    window.addEventListener("pagehide", hide);
    window.addEventListener("pageshow", restored);
    window.addEventListener("focus", foreground);
    window.addEventListener("online", foreground);
    document.addEventListener("visibilitychange", foreground);
    const interval = window.setInterval(checkMarker, 2000);
    const heartbeat = me ? window.setInterval(() => void verify(), 30_000) : undefined;
    return () => {
      active = false;
      unsubscribe();
      window.clearTimeout(expiryTimer);
      window.clearInterval(interval);
      window.clearInterval(heartbeat);
      window.removeEventListener("storage", replaced);
      window.removeEventListener("pagehide", hide);
      window.removeEventListener("pageshow", restored);
      window.removeEventListener("focus", foreground);
      window.removeEventListener("online", foreground);
      document.removeEventListener("visibilitychange", foreground);
    };
  }, [me, enabled, keepLocation, leave]);
  return leave;
}

export type SessionProps = { me: Me; signOut: (zh?: boolean) => Promise<void>; leave: (path: string) => void };

export function SessionGate({ area, workspace: Workspace }: {
  area: "patient" | "staff" | "caregiver";
  workspace: ComponentType<SessionProps>;
}) {
  const router = useRouter();
  const { toast } = useToast();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);
  const leave = useBrowserAccount(me, Boolean(me), false, setMe);
  useEffect(() => {
    let alive = true;
    const marker = browserMarker();
    api
      .me()
      .then((m) => {
        if (!alive) return;
        if (browserMarker() !== marker) return leave();
        setCsrfToken(m.csrf_token);
        const home = homeForRole(m.role);
        if (home !== (area === "staff" ? "/nurse" : "/" + area)) return router.replace(home);
        setMe(m);
      })
      .catch((e) => {
        if (!alive) return;
        if (e instanceof ApiError && e.status === 401) router.replace("/login");
        else setError(e instanceof Error ? e.message : "Could not load your account.");
      });
    return () => {
      alive = false;
    };
  }, [area, router, leave]);

  const signOut = async (zh = false) => {
    try {
      await api.logout();
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) {
        toast({ tone: "danger", title: zh ? "尚未退出登录" : "You’re still signed in",
          description: zh ? "请检查连接，然后重试。" : "Check your connection and try again." });
        return;
      }
    }
    leave("/login");
  };
  if (error) return <main className="mx-auto max-w-md p-6"><Notice tone="danger">{error}</Notice></main>;
  if (!me) return <main className="grid min-h-dvh place-items-center"><Spinner label="Loading your workspace" /></main>;
  return <Workspace me={me} signOut={signOut} leave={leave} />;
}
