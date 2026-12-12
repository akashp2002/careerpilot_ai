import { Navigate, Outlet } from "react-router";
import { useAuth } from "../context/AuthContext";
import { DEMO_ENDED_KEY } from "../sessionStorageKeys";

export default function ProtectedRoute() {
  const { isAuthenticated } = useAuth();

  if (!isAuthenticated) {
    // A demo that ran out goes home, where it says so and can start a new one
    return <Navigate to={sessionStorage.getItem(DEMO_ENDED_KEY) ? "/" : "/login"} replace />;
  }

  return <Outlet />;
}
