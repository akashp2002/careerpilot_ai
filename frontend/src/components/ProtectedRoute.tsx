import { Navigate, Outlet } from "react-router";
import { useAuth } from "../context/AuthContext";
import { ACCOUNT_DELETED_KEY, DEMO_ENDED_KEY } from "../sessionStorageKeys";

export default function ProtectedRoute() {
  const { isAuthenticated } = useAuth();

  if (!isAuthenticated) {
    // A demo that ran out, or an account just deleted, goes home, where it says so
    const goesHome = sessionStorage.getItem(DEMO_ENDED_KEY) || sessionStorage.getItem(ACCOUNT_DELETED_KEY);
    return <Navigate to={goesHome ? "/" : "/login"} replace />;
  }

  return <Outlet />;
}
