"use client";
import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import type { Me } from "@kiro/contracts";
import { api, ApiError, SESSION_CHANGE_KEY, setCsrfToken } from "./api";
import { useToast } from "@/components/ui";

export const isStaffRole = (role: string) => role === "nurse" || role === "doctor";

export function homeForRole(role: Me["role"]) {
  if (isStaffRole(role)) return "/nurse";
  if (role === "caregiver") return "/caregiver";
  return role === "patient" ? "/patient" : "/login";
}

/** Shared devices may suspend background tabs. Verify the cookie again when the user comes back. */
export function useBrowserAccount(me: Me | null, enabled: boolean, keepLocation = false) {
  useEffect(() => {
    if (!enabled) return;
    let active = true;
    let checking = false;
    const changed = (path = "/") => {
      if (keepLocation) window.location.reload();
      else window.location.replace(path);
    };
    function replaced(event: StorageEvent) {
      if (event.key === SESSION_CHANGE_KEY) changed();
    }
    function browserMarker() {
      try { return window.localStorage.getItem(SESSION_CHANGE_KEY); }
      catch { return null; }
    }
    let marker = browserMarker();
    function checkMarker() {
      if (document.hidden) return;
      const newest = browserMarker();
      if (newest !== null && newest !== marker) {
        marker = newest;
        changed();
      }
    }
    async function foreground() {
      if (document.hidden || checking) return;
      checking = true;
      try {
        const current = await api.me();
        if (active && (current.id !== me?.id || current.csrf_token !== me?.csrf_token)) changed();
      } catch (error) {
        if (active && me && error instanceof ApiError && error.status === 401) changed("/login");
      } finally {
        checking = false;
      }
    }
    function restored(event: PageTransitionEvent) {
      if (event.persisted) window.location.reload();
    }
    window.addEventListener("storage", replaced);
    window.addEventListener("pageshow", restored);
    window.addEventListener("focus", foreground);
    document.addEventListener("visibilitychange", foreground);
    // Some WebKit windows share storage and cookies but omit the storage/focus event.
    // Checking the local nonce costs no network traffic while the account stays the same.
    const interval = window.setInterval(checkMarker, 2000);
    return () => {
      active = false;
      window.clearInterval(interval);
      window.removeEventListener("storage", replaced);
      window.removeEventListener("pageshow", restored);
      window.removeEventListener("focus", foreground);
      document.removeEventListener("visibilitychange", foreground);
    };
  }, [me, enabled, keepLocation]);
}

/** Loads the authenticated identity. The server decides the role; we only route to the matching screen. */
export function useSession(area: "patient" | "staff" | "caregiver") {
  const router = useRouter();
  const { toast } = useToast();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let alive = true;
    api
      .me()
      .then((m) => {
        if (!alive) return;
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
  }, [area, router]);

  useBrowserAccount(me, Boolean(me));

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
    setCsrfToken("");
    window.location.replace("/login");
  };
  return { me, error, signOut };
}
