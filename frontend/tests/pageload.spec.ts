import { test, expect } from '@playwright/test';

// A deploy replaces the page files, so a tab opened before it can ask for one
// that no longer exists.
const AUTH_PAGE_FILE = /AuthPage(\.tsx|-[^/]*\.js)/;

test.describe('Missing page files', () => {
  test('the page reloads once and opens', async ({ page }) => {
    let requests = 0;
    await page.route(AUTH_PAGE_FILE, (route) => (++requests === 1 ? route.abort() : route.continue()));

    await page.goto('/login');

    await expect(page.locator('h1')).toHaveText('Sign in to CareerPilot');
    expect(requests).toBe(2);
  });

  test('a file that stays missing gets a message, not endless reloads', async ({ page }) => {
    let requests = 0; // one per page load; load events also count Firefox's blank first page
    await page.route(AUTH_PAGE_FILE, (route) => {
      requests++;
      return route.abort();
    });

    await page.goto('/login');

    await expect(page.getByRole('alert')).toContainText("This page didn't load");
    await page.waitForTimeout(1000);
    expect(requests).toBe(2);
  });
});
