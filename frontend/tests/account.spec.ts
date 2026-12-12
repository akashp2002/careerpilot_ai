import { test, expect } from '@playwright/test';

test('deleting an account needs the password and is final', async ({ page }) => {
  const email = `delete_${crypto.randomUUID()}@example.com`;
  const password = 'SecurePassword123!';

  await page.goto('/login?mode=signup');
  await page.fill('input[type="email"]', email);
  await page.fill('input[type="password"]', password);
  await page.click('button[type="submit"]');
  await expect(page.locator('h1')).toContainText('Upload your resume');

  await page.getByRole('link', { name: 'Account' }).click();
  await expect(page.locator('h1')).toHaveText('Your account');
  await page.getByRole('button', { name: 'Delete my account' }).click();

  // A wrong password deletes nothing and doesn't sign the person out
  await page.getByLabel('Enter your password to confirm').fill('not-my-password');
  await page.getByRole('button', { name: 'Delete permanently' }).click();
  await expect(page.getByRole('alert')).toHaveText("That password isn't right.");

  await page.getByLabel('Enter your password to confirm').fill(password);
  await page.getByRole('button', { name: 'Delete permanently' }).click();
  await expect(page).toHaveURL(/\/$/);
  await expect(page.getByRole('status')).toContainText('Your account has been deleted');

  await page.goto('/login');
  await page.fill('input[type="email"]', email);
  await page.fill('input[type="password"]', password);
  await page.click('button[type="submit"]');
  await expect(page.locator('.auth-error-banner')).toBeVisible();
});
