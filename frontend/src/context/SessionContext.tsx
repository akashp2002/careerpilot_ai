import { createContext, useContext, useState, type ReactNode } from "react";
import { useAuth } from "./AuthContext";
import { SESSION_ID_KEY as STORAGE_KEY } from "../sessionStorageKeys";

interface SessionContextValue {
  sessionId: string | null;
  setSessionId: (id: string | null) => void;
}

const SessionContext = createContext<SessionContextValue | undefined>(undefined);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [sessionId, setSessionIdState] = useState<string | null>(() =>
    sessionStorage.getItem(STORAGE_KEY)
  );

  // Forget the previous user's search when they sign out. Adjusting state
  // during render when an input changes is React's recommended alternative
  // to resetting it in an effect.
  const { token } = useAuth();
  const [prevToken, setPrevToken] = useState(token);
  if (token !== prevToken) {
    setPrevToken(token);
    if (!token) setSessionIdState(null);
  }

  const setSessionId = (id: string | null) => {
    setSessionIdState(id);
    if (id) {
      sessionStorage.setItem(STORAGE_KEY, id);
    } else {
      sessionStorage.removeItem(STORAGE_KEY);
    }
  };

  return (
    <SessionContext.Provider value={{ sessionId, setSessionId }}>
      {children}
    </SessionContext.Provider>
  );
}

export function useSession() {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession must be used within SessionProvider");
  return ctx;
}