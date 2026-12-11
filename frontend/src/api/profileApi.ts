import { apiClient } from "./client";
import type { VerificationStatus } from "./types";

export interface ProfileIssue {
  label: string;
  value: string;
  status: Exclude<VerificationStatus, "verified">;
  evidence: string | null;
}

export interface ProfileCheck {
  checked_count: number;
  flagged_count: number;
  partial_count: number;
  issues: ProfileIssue[];
}

export interface ProfileStatus {
  has_profile: boolean;
  name?: string | null;
  skills?: string[];
  skill_count?: number;
  extra_skill_count?: number;
  experience_count?: number;
  check?: ProfileCheck;
  warnings?: string[];
}

export async function getProfileStatus(): Promise<ProfileStatus> {
  const response = await apiClient.get<ProfileStatus>("/api/profile/status");
  return response.data;
}
