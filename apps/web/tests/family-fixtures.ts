import { type APIRequestContext, expect } from "@playwright/test";
import type { FamilyLink } from "../lib/family";

export async function signIn(request: APIRequestContext, email: string, signup = false) {
  const account = { email, password: "kiro-demo" };
  const response = await request.post(signup ? "/api/v1/auth/caregiver/signup" : "/api/v1/auth/login", {
    data: signup ? { ...account, display_name: "Family reviewer" } : account,
  });
  expect(response.ok()).toBeTruthy();
  const me = await response.json();
  return async (method: string, path: string, data?: unknown) => {
    const response = await request.fetch("/api/v1/" + path, {
      method,
      data,
      headers: { "x-kiro-csrf": me.csrf_token },
    });
    expect(response.ok(), `${method} ${path.split("/")[0]} returned ${response.status()}`).toBeTruthy();
    return response;
  };
}

type AccountRequest = Awaited<ReturnType<typeof signIn>>;

export async function requestLink(owner: AccountRequest, patient: AccountRequest): Promise<FamilyLink> {
  const invite = await (await patient("POST", "family/invitations", {})).json();
  return (await owner("POST", "family/invitations/accept", { code: invite.code })).json();
}

export async function confirmLink(patient: AccountRequest, pending: FamilyLink): Promise<FamilyLink> {
  return (
    await patient("POST", `family/links/${pending.id}/confirm`, { expected_version: pending.version })
  ).json();
}
