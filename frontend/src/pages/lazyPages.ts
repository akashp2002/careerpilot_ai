import { lazy } from "react";

// The landing page is in the first download; the app's other pages load on
// first use, so a visitor isn't sent code for screens they may never open.
const loadDashboard = () => import("./DashboardPage");
const loadReview = () => import("./ReviewPage");
const loadAuth = () => import("./AuthPage");

export const DashboardPage = lazy(loadDashboard);
export const ReviewPage = lazy(loadReview);
export const AuthPage = lazy(loadAuth);

/** Fetches the other pages in the background once the landing page is up, so
 * the demo and sign-in open without a wait. */
export function preloadPages() {
  void loadDashboard();
  void loadReview();
  void loadAuth();
}
