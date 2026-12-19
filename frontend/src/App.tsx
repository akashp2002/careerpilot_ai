import { Suspense } from "react";
import { Routes, Route } from "react-router";
import {
  AccountPage,
  AuthPage,
  DashboardPage,
  NotFoundPage,
  OpenSearchPage,
  PreferencesPage,
  ReviewPage,
  SavedJobsPage,
  SearchesPage,
} from "./pages/lazyPages";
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
      <Route
        path="/login"
        element={
          <Suspense fallback={null}>
            <AuthPage />
          </Suspense>
        }
      />
      <Route element={<ProtectedRoute />}>
        <Route
          path="/review"
          element={
            <AppShell>
              <ReviewPage />
            </AppShell>
          }
        />
        <Route
          path="/searches"
          element={
            <AppShell>
              <SearchesPage />
            </AppShell>
          }
        />
        <Route
          path="/searches/:sessionId"
          element={
            <AppShell>
              <OpenSearchPage />
            </AppShell>
          }
        />
        <Route
          path="/saved"
          element={
            <AppShell>
              <SavedJobsPage />
            </AppShell>
          }
        />
        <Route
          path="/preferences"
          element={
            <AppShell>
              <PreferencesPage />
            </AppShell>
          }
        />
        <Route
          path="/account"
          element={
            <AppShell>
              <AccountPage />
            </AppShell>
          }
        />
      </Route>
      <Route
        path="*"
        element={
          <Suspense fallback={null}>
            <NotFoundPage />
          </Suspense>
        }
      />
    </Routes>
  );
}
