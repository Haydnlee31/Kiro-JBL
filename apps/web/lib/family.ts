import type { ApiSchema, CompanionSessionDetail, Me } from "@kiro/contracts";
import { request, sessionRequest } from "./api";

export type FamilyHome = ApiSchema<"FamilyHomeOut">;
export type FamilyLink = FamilyHome["links"][number];
export type FamilyAgent = FamilyHome["agents"][number];
export type Grants = FamilyLink["grants"];
export type SharedCare = ApiSchema<"FamilySharedOut">;
export type FamilyReview = ApiSchema<"FamilyReviewOut">;
export type VoiceCapabilities = ApiSchema<"VoiceCapabilities">;
export type FamilyInvite = ApiSchema<"FamilyInvitationCode">;
export type UiText = (english: string, chinese: string) => string;

export const grantLabels = [
  ["summaries", "Family companion recaps", "家属 AI 陪伴聊天摘要"],
  ["transcripts", "Full family companion transcripts", "家属 AI 陪伴完整对话"],
  ["checkins", "Confirmed check-ins", "已确认的日常记录"],
  ["appointments", "Appointments", "就诊预约"],
  ["instructions", "Clinician-approved instructions", "医护人员已批准的指示"],
] as const;

export const familyApi = {
  signup: (display_name: string, email: string, password: string) =>
    sessionRequest<Me>("/v1/auth/caregiver/signup", { display_name, email, password }),
  home: () => request<FamilyHome>("GET", "/v1/family"),
  capabilities: () => request<VoiceCapabilities>("GET", "/v1/family/voice-capabilities"),
  invite: () => request<FamilyInvite>("POST", "/v1/family/invitations", {}),
  cancelInvite: (id: string) => request<unknown>("DELETE", `/v1/family/invitations/${id}`),
  accept: (code: string) => request<FamilyLink>("POST", "/v1/family/invitations/accept", { code }),
  confirm: (link: FamilyLink) =>
    request<FamilyLink>("POST", `/v1/family/links/${link.id}/confirm`, { expected_version: link.version }),
  revoke: (link: FamilyLink) =>
    request<unknown>("POST", `/v1/family/links/${link.id}/revoke`, { expected_version: link.version }),
  grants: (link: FamilyLink, grants: Grants) =>
    request<FamilyLink>("PATCH", `/v1/family/links/${link.id}/grants`, { grants, expected_version: link.version }),
  createAgent: (link: FamilyLink, name: string) =>
    request<FamilyAgent>("POST", `/v1/family/links/${link.id}/agents`, { name }),
  updateAgent: (a: FamilyAgent, changes: { name?: string; enabled?: boolean }) =>
    request<FamilyAgent>("PATCH", `/v1/family/agents/${a.id}`, { ...changes, expected_version: a.version }),
  deleteAgent: (a: FamilyAgent) =>
    request<unknown>("DELETE", `/v1/family/agents/${a.id}`, { expected_version: a.version }),
  voiceConsent: (a: FamilyAgent, allow: boolean) =>
    request<FamilyAgent>("POST", `/v1/family/agents/${a.id}/voice-consent`, {
      allow,
      expected_version: a.version,
    }),
  enroll: (a: FamilyAgent, language: "zh" | "en", data: { audio_wav_base64: string } | { use_fixture: true }) =>
    request<void>("POST", `/v1/family/agents/${a.id}/voice/enroll`, {
      ...data,
      consent: true,
      language,
      expected_version: a.version,
    }),
  preview: (a: FamilyAgent, language: "zh" | "en") =>
    request<Blob>("POST", `/v1/family/agents/${a.id}/voice/preview`, { language }, { raw: true }),
  voiceAction: (a: FamilyAgent, action: "pause" | "resume" | "delete") =>
    request<void>(
      action === "delete" ? "DELETE" : "POST",
      `/v1/family/agents/${a.id}/voice${action === "delete" ? "" : "/" + action}`,
      { expected_version: a.version },
    ),
  shared: (id: string) => request<SharedCare>("GET", `/v1/family/links/${id}/shared`),
  start: (link: FamilyLink, a: FamilyAgent, voice: boolean) =>
    request<CompanionSessionDetail>("POST", "/v1/companion/sessions", {
      mode: voice ? "voice" : "text",
      use_family_voice: voice,
      family_agent_id: a.id,
      acknowledge_ai: true,
      expected_link_version: link.version,
      expected_agent_version: a.version,
    }),
  review: (id: string) => request<FamilyReview>("GET", `/v1/family/sessions/${id}/review`),
  share: (id: string, share_recap: boolean, share_transcript: boolean, review_token: string) =>
    request<FamilyReview>("POST", `/v1/family/sessions/${id}/share`, {
      share_recap,
      share_transcript,
      review_token,
    }),
};
