import { Routes, Route } from "react-router";
import DashboardPage from "./pages/DashboardPage";
import ReviewPage from "./pages/ReviewPage";
import AuthPage from "./pages/AuthPage";
import LandingPage from "./pages/LandingPage";
import ProtectedRoute from "./components/ProtectedRoute";
import AppShell from "./components/layout/AppShell";
import { useAuth } from "./context/AuthContext";

/** Signed in: the search dashboard. Signed out: the landing page. */
function Home() {
  const { isAuthenticated } = useAuth();
  if (!isAuthenticated) return <LandingPage />;
  return (
    <AppShell>
      <DashboardPage />
    </AppShell>
  );
}

export default function App() {
  return (
    <Routes>
      <Route path="/" element={<Home />} />
      <Route path="/login" element={<AuthPage />} />
      <Route element={<ProtectedRoute />}>
        <Route
          path="/review"
          element={
            <AppShell>
              <ReviewPage />
            </AppShell>
          }
        />
      </Route>
    </Routes>
  );
}
