import { test, expect } from '@playwright/test';

test.describe('Live demo', () => {
  test('a visitor can try the app without an account', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('button', { name: 'Try the live demo' }).first().click();

    // A private guest account with the sample resume already loaded
    await expect(page.locator('h1')).toHaveText('Find your next role');
    await expect(page.locator('.profile-info h2')).toContainText('sample candidate');
    await expect(page.locator('.demo-bar')).toContainText("You're using the live demo");
    await expect(page.getByRole('textbox', { name: "Describe the job you're looking for" })).toBeVisible();
  });

  test('leaving the demo returns to the landing page', async ({ page }) => {
    await page.goto('/login');
    await page.getByRole('button', { name: 'Try the live demo, no sign-up' }).click();
    await expect(page.locator('.demo-badge')).toBeVisible();

    await page.click('.sign-out-btn');
    await expect(page.locator('h1')).toHaveText('Find jobs that actually fit your resume.');
  });
});
