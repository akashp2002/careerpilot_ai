import { apiClient } from "./client";

export interface AuthResponse {
  access_token: string;
  token_type: string;
}

export async function loginUser(email: string, password: string): Promise<AuthResponse> {
  // OAuth2PasswordRequestForm requires form data
  const formData = new URLSearchParams();
  formData.append("username", email);
  formData.append("password", password);

  const response = await apiClient.post<AuthResponse>("/api/auth/login", formData, {
    headers: { "Content-Type": "application/x-www-form-urlencoded" },
  });
  return response.data;
}

export async function registerUser(email: string, password: string): Promise<AuthResponse> {
  const response = await apiClient.post<AuthResponse>("/api/auth/register", {
    email,
    password,
  });
  return response.data;
}

/** A private demo account with a sample resume, deleted after 24 hours */
export async function startGuestSession(): Promise<AuthResponse> {
  const response = await apiClient.post<AuthResponse>("/api/auth/guest");
  return response.data;
}

export interface GuestStatus {
  expires_at: string;
  searches_left: number;
  explanations_left: number;
  limits: { search: number; explanation: number; upload: number };
}

export interface CurrentUser {
  email: string | null;
  is_guest: boolean;
  guest: GuestStatus | null;
}

export async function getCurrentUser(): Promise<CurrentUser> {
  const response = await apiClient.get<CurrentUser>("/api/auth/me");
  return response.data;
}
