import { test, expect } from '@playwright/test';

// A resume whose words lost their spaces once ran out of this box
test('long unbroken resume text stays inside the profile check', async ({ page }) => {
  const token = ['e30', Buffer.from(JSON.stringify({ sub: 'u1', exp: 4102444800 })).toString('base64url'), 'x'].join('.');
  await page.addInitScript((value) => localStorage.setItem('token', value), token);
  const long = 'backedworkflowpersistenceusingAsyncPostgresSaverandrankingrelevancebycombiningsemanticembeddings';
  const headers = {
    'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*',
  };
  await page.route(/\/api\//, async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.startsWith('/src/')) return route.continue();
    if (route.request().method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    if (path === '/api/auth/me') {
      return route.fulfill({ headers, json: { id: 'u1', email: 'someone@example.com', is_guest: false, guest: null } });
    }
    if (path === '/api/profile/status') {
      return route.fulfill({ headers, json: {
        has_profile: true, name: 'Test Person', skills: ['Python'], skill_count: 1, experience_count: 1,
        warnings: [],
        check: { checked_count: 9, flagged_count: 1, partial_count: 1, issues: [
          { label: 'Skill', value: 'AsyncPostgresSaver', status: 'partial', evidence: long },
          { label: 'Project 1 · technology', value: long, status: 'unverified', evidence: null },
        ] },
      } });
    }
    return route.fulfill({ headers, json: [] });
  });

  for (const width of [1280, 375]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto('/');
    const box = page.getByRole('region', { name: 'Profile check' });
    await expect(box.getByText('Partly found', { exact: true })).toBeVisible();
    expect(await box.evaluate((el) => el.scrollWidth - el.clientWidth)).toBeLessThanOrEqual(0);
  }
});
