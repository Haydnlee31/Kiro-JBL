"use client";
import { useRouter } from "next/navigation";
import { useEffect } from "react";
import { api } from "@/lib/api";
import { homeForRole } from "@/lib/session";
import { KiroAvatar } from "@/components/brand/KiroAvatar";
import { Spinner } from "@/components/ui";

export default function Home() {
  const router = useRouter();
  useEffect(() => {
    api
      .me()
      .then((m) => router.replace(homeForRole(m.role)))
      .catch(() => router.replace("/login"));
  }, [router]);
  return (
    <main className="flex min-h-dvh flex-col items-center justify-center gap-5">
      <KiroAvatar size={56} state="thinking" />
      <Spinner className="sr-only" />
    </main>
  );
}
