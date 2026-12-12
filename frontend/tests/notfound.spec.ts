import { test, expect } from '@playwright/test';

test('an address that does not exist says so and leads home', async ({ page }) => {
  for (const path of ['/register', '/searches/one/two']) {
    await page.goto(path);
    await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible();
  }
  await page.getByRole('link', { name: 'Go to the home page' }).click();
  await expect(page).toHaveURL('/');
  await expect(page.getByRole('link', { name: 'Create an account' }).first()).toBeVisible();
});
