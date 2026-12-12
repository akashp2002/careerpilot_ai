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

  test('a guest can use their own resume without leaving the demo', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('button', { name: 'Try the live demo' }).first().click();
    await expect(page.locator('.demo-badge')).toBeVisible();

    await page.getByRole('button', { name: 'Use your own resume →' }).click();
    await expect(page.getByRole('heading', { name: 'Use your own resume' })).toBeVisible();
    await expect(page.locator('.demo-badge')).toBeVisible(); // still in the demo
  });

  test('creating an account from the demo keeps the visitor signed in', async ({ page }) => {
    await page.goto('/');
    await page.getByRole('button', { name: 'Try the live demo' }).first().click();
    await expect(page.locator('.demo-badge')).toBeVisible();

    await page.getByRole('button', { name: 'Create free account' }).first().click();
    await expect(page.locator('h1')).toHaveText('Create your account');
    await expect(page.locator('.auth-subtitle')).toContainText('Your demo becomes your account');
    await page.fill('input[type="email"]', `demo_${Date.now()}@example.com`);
    await page.fill('input[type="password"]', 'SecurePassword123!');
    await page.click('button[type="submit"]');

    // Only the sample resume was used, so the new account starts clean
    await expect(page.locator('h1')).toContainText('Upload your resume');
    await expect(page.locator('.demo-badge')).toHaveCount(0);
  });

  test('an expired demo says it ended instead of asking to sign in', async ({ page }) => {
    const part = (value: object) => Buffer.from(JSON.stringify(value)).toString('base64url');
    const expired = `${part({ alg: 'HS256', typ: 'JWT' })}.${part({ sub: 'guest', guest: true, exp: 1 })}.signature`;
    await page.goto('/');
    await page.evaluate((token) => localStorage.setItem('token', token), expired);

    await page.goto('/review');

    await expect(page).toHaveURL(/\/$/);
    await expect(page.locator('.demo-ended')).toContainText('Your demo has ended');
    await page.getByRole('button', { name: 'Dismiss' }).click();
    await expect(page.locator('.demo-ended')).toHaveCount(0);
  });

  test('leaving the demo returns to the landing page', async ({ page }) => {
    await page.goto('/login');
    await page.getByRole('button', { name: 'Try the live demo, no sign-up' }).click();
    await expect(page.locator('.demo-badge')).toBeVisible();

    await page.click('.sign-out-btn');
    await expect(page.locator('h1')).toHaveText('Find jobs that actually fit your resume.');
  });
});
