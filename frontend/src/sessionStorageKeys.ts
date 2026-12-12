// Per-tab search state. Cleared on logout so the next person to sign in
// on this browser doesn't see the previous user's results.
export const SESSION_ID_KEY = "careerpilot_session_id";
export const LAST_RESULT_KEY = "careerpilot_last_result";

// Set when a demo guest's 24 hours ran out, so the home page can say so
// instead of showing a sign-in form. Not search state: logout keeps it.
export const DEMO_ENDED_KEY = "careerpilot_demo_ended";

// Set when someone deletes their account, so the home page can confirm it.
export const ACCOUNT_DELETED_KEY = "careerpilot_account_deleted";

// Fired when the API rejects our token (expired or revoked).
export const AUTH_EXPIRED_EVENT = "careerpilot:auth-expired";

export function clearSearchState() {
  sessionStorage.removeItem(SESSION_ID_KEY);
  sessionStorage.removeItem(LAST_RESULT_KEY);
}
