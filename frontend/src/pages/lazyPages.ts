import { lazy, type ComponentType } from "react";
import PageLoadFailed from "../components/PageLoadFailed";

type PageModule = { default: ComponentType };

// The landing page is in the first download; the app's other pages load on
// first use, so a visitor isn't sent code for screens they may never open.
const loadDashboard = () => import("./DashboardPage");
const loadReview = () => import("./ReviewPage");
const loadAuth = () => import("./AuthPage");
const loadSearches = () => import("./SearchesPage");
const loadOpenSearch = () => import("./OpenSearchPage");
const loadSavedJobs = () => import("./SavedJobsPage");
const loadPreferences = () => import("./PreferencesPage");
const loadAccount = () => import("./AccountPage");
const loadNotFound = () => import("./NotFoundPage");

/** A deploy replaces the page files, so a tab opened before it can ask for one
 * that's gone. Reloading gets the new version. It's tried once per page, so a
 * file that really can't be loaded doesn't reload forever. */
function lazyPage(name: string, load: () => Promise<PageModule>) {
  const reloadedKey = `careerpilot_reloaded_${name}`;
  return lazy(async (): Promise<PageModule> => {
    try {
      const page = await load();
      sessionStorage.removeItem(reloadedKey);
      return page;
    } catch {
      if (sessionStorage.getItem(reloadedKey)) {
        sessionStorage.removeItem(reloadedKey);
        return { default: PageLoadFailed };
      }
      sessionStorage.setItem(reloadedKey, "1");
      window.location.reload();
      return new Promise<never>(() => {}); // the page is on its way out
    }
  });
}

export const DashboardPage = lazyPage("dashboard", loadDashboard);
export const ReviewPage = lazyPage("review", loadReview);
export const AuthPage = lazyPage("auth", loadAuth);
export const SearchesPage = lazyPage("searches", loadSearches);
export const OpenSearchPage = lazyPage("open-search", loadOpenSearch);
export const SavedJobsPage = lazyPage("saved-jobs", loadSavedJobs);
export const PreferencesPage = lazyPage("preferences", loadPreferences);
export const AccountPage = lazyPage("account", loadAccount);
export const NotFoundPage = lazyPage("not-found", loadNotFound);

/** Fetches the other pages in the background once the landing page is up, so
 * the demo and sign-in open without a wait. A failure here is left for when
 * the page is opened. */
export function preloadPages() {
  for (const load of [loadDashboard, loadReview, loadAuth]) load().catch(() => {});
}
