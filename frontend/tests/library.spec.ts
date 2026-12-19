import { test, expect, type Page } from '@playwright/test';

// The server's answers are made up here: a real search would need the job
// boards and AI models, and signing in for real counts towards the sign-up limit.
const SESSION = 'u1:first';

const job = (id: string, title: string, postedDaysAgo: number) => ({
  id, title, company: 'Northwind', location: 'Pune', redirect_url: 'https://example.com/job', source: 'adzuna',
  required_skills: ['Python'], preferred_skills: [], seniority_level: null, min_experience_years: null,
  employment_type: null, key_responsibilities: [], salary_min: 800000, salary_max: 1400000, salary_currency: 'INR',
  posted_at: new Date(Date.now() - postedDaysAgo * 86_400_000).toISOString(), remote: false,
  match_score: 80, match_tier: 'good', score_breakdown: { matched_skills: ['Python'], missing_skills: [], data_completeness: 100 },
});

async function signedInWithASearch(page: Page, jobs: ReturnType<typeof job>[] = [job('j1', 'Backend Engineer', 3), job('j2', 'Python Developer', 75)]) {
  const now = new Date().toISOString();
  let searches = [
    { session_id: SESSION, status: 'awaiting_review', updated_at: now, role: 'Backend Engineer', locations: ['Pune', 'Remote'], good: 2, total: 2 },
    { session_id: 'u1:cut-off', status: 'failed', updated_at: now, role: 'Data Analyst', locations: [], good: null, total: null },
  ];
  let saved: { id: number; job: object; saved_at: string; applied_at: string | null }[] = [];

  const token = ['e30', Buffer.from(JSON.stringify({ sub: 'u1', exp: 4102444800 })).toString('base64url'), 'x'].join('.');
  await page.addInitScript((value) => localStorage.setItem('token', value), token);

  await page.route(/\/api\//, async (route) => {
    const request = route.request();
    const path = decodeURIComponent(new URL(request.url()).pathname);
    if (path.startsWith('/src/')) return route.continue(); // the app's own source files, from the dev server
    const headers = {
      'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*',
    };
    const answer = (body: unknown, status = 200) => route.fulfill({ status, headers, json: body });
    const method = request.method();

    if (method === 'OPTIONS') return route.fulfill({ status: 204, headers });
    if (path === '/api/auth/me') return answer({ id: 'u1', email: 'someone@example.com', is_guest: false, guest: null });
    if (path === '/api/searches') return answer(searches);
    if (path === `/api/searches/${SESSION}/ratings`) return answer({ j2: -1 });
    if (path === `/api/jobs/sessions/${SESSION}/events`) {
      const result = { session_id: SESSION, status: 'awaiting_review', ranked_jobs: jobs, explanations: {},
        preferences: { role: 'Backend Engineer', locations: ['Pune', 'Remote'] }, iteration: 0,
        search_log: [
          { step: 'reflect', round: 0, ranked: 20, strong_matches: 1, threshold: 60, needed: 4, decision: 'broaden', problem: 'too_senior',
            counts: { missed: 19, too_senior: 12, other_language: 2, little_detail: 0 }, skip_titles: ['lead', 'staff'] },
          { step: 'reflect', round: 1, ranked: 30, strong_matches: 1, threshold: 60, needed: 4, decision: 'stalled',
            suggestions: [{ text: 'Include remote jobs', request: 'include remote jobs too' }, { text: 'Add another city', request: null }] },
        ] };
      return route.fulfill({ headers, contentType: 'text/event-stream', body: `data: ${JSON.stringify({ type: 'complete', result })}\n\n` });
    }
    if (path.startsWith('/api/searches/') && method === 'DELETE') {
      searches = searches.filter((s) => !path.endsWith(s.session_id));
      return route.fulfill({ status: 204, headers });
    }
    if (path === '/api/saved-jobs' && method === 'GET') return answer(saved);
    if (path === '/api/saved-jobs') {
      const added = { id: saved.length + 1, job: jobs.find((j) => j.id === request.postDataJSON().job_id)!, saved_at: now, applied_at: null };
      saved = [added, ...saved];
      return answer(added);
    }
    if (path.startsWith('/api/saved-jobs/')) {
      const row = saved.find((s) => path.endsWith(`/${s.id}`))!;
      if (method === 'DELETE') {
        saved = saved.filter((s) => s !== row);
        return route.fulfill({ status: 204, headers });
      }
      row.applied_at = request.postDataJSON().applied ? now : null;
      return answer(row);
    }
    return answer({ detail: 'Not found' }, 404);
  });
}

test.beforeEach(async ({ page }) => signedInWithASearch(page));

test('an earlier search opens with its ratings, and a job saved from it can be marked applied', async ({ page }) => {
  await page.goto('/searches');
  await expect(page.getByText('2 good matches out of 2 roles')).toBeVisible();
  await expect(page.getByText("Didn't finish")).toBeVisible();

  await page.getByRole('link', { name: 'Backend Engineer' }).click();
  await expect(page.locator('h1')).toHaveText('2 good matches out of 2 roles');
  const second = page.locator('.job-card').nth(1);
  await expect(second.getByRole('button', { name: 'Not a good match' })).toHaveAttribute('aria-pressed', 'true');
  await second.getByRole('button', { name: 'Save' }).click();
  await expect(second.getByRole('button', { name: 'Saved' })).toHaveAttribute('aria-pressed', 'true');

  await page.getByRole('link', { name: 'Saved jobs' }).click();
  await expect(page.getByRole('heading', { name: 'To apply · 1' })).toBeVisible();
  await expect(page.getByText('it may be filled')).toBeVisible(); // posted 75 days ago
  await page.getByRole('button', { name: 'Mark as applied' }).click();
  await expect(page.getByRole('heading', { name: 'Applied · 1' })).toBeVisible();
  await expect(page.getByText('Applied today')).toBeVisible();

  await page.getByRole('button', { name: 'Remove Python Developer' }).click();
  await expect(page.getByText('Nothing saved yet')).toBeVisible();
});

test('deleting a search asks first', async ({ page }) => {
  await page.goto('/searches');
  await page.getByRole('button', { name: 'Delete the search for Backend Engineer' }).click();
  await page.getByRole('button', { name: 'Keep it' }).click();
  await expect(page.getByRole('link', { name: 'Backend Engineer' })).toBeVisible();

  await page.getByRole('button', { name: 'Delete the search for Backend Engineer' }).click();
  await page.getByRole('button', { name: 'Yes, delete' }).click();
  await expect(page.getByRole('link', { name: 'Backend Engineer' })).toHaveCount(0);
  await expect(page.getByText("Didn't finish")).toBeVisible();
});

test('the menu fits a phone', async ({ page }) => {
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto('/saved');
  await expect(page.getByRole('link', { name: 'History' })).toBeVisible();
  await expect(page.getByRole('link', { name: 'Account' })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(360);
  const wrapped = await page.locator('.app-nav-link').evaluateAll((links) => links.map((l) => (l as HTMLElement).innerText.includes('\n')));
  expect(wrapped).not.toContain(true);
});

test('a search that ended short says why it searched again and what to change', async ({ page }) => {
  await page.goto('/searches');
  await page.getByRole('link', { name: 'Backend Engineer' }).click();
  await expect(page.getByRole('button', { name: 'Include remote jobs' })).toBeVisible();

  await page.getByRole('button', { name: /How I searched/ }).click();
  await expect(page.getByText('12 others ask for more experience than you have, so I skipped lead, staff titles')).toBeVisible();
  await expect(page.getByText('searching wider added no good match, so I stopped')).toBeVisible();

  // Needs more from the user, so it opens the box instead of sending anything
  await page.getByRole('button', { name: 'Add another city' }).click();
  await expect(page.getByLabel('Tell me what to change, in your own words')).toBeVisible();
});

test('jobs missing a must-have skill are set apart and not counted', async ({ page }) => {
  const checked = (id: string, title: string, fastapi: string) => ({
    ...job(id, title, 3), must_have_state: fastapi, pay_state: 'unknown',
    must_haves: [{ name: 'Python', state: 'met' }, { name: 'FastAPI', state: fastapi }],
    nice_to_haves: [{ name: 'AWS', state: 'missing' }],
  });
  await page.unrouteAll();
  await signedInWithASearch(page, [
    checked('a', 'API Engineer', 'met'), checked('b', 'Cloud Engineer', 'unknown'), checked('c', 'Web Engineer', 'missing'),
  ]);
  await page.goto('/searches');
  await page.getByRole('link', { name: 'Backend Engineer' }).click();

  await expect(page.locator('h1')).toHaveText('2 good matches out of 3 roles');
  await expect(page.getByRole('heading', { name: 'Has everything you asked for · 1' })).toBeVisible();
  const unsure = page.locator('.job-card', { hasText: 'Cloud Engineer' });
  await expect(unsure.locator('.asked-for')).toHaveText(/Python ✓FastAPI: can't tellYour minimum pay: can't tell/);

  const lacking = page.getByRole('heading', { name: 'Web Engineer' });
  await expect(lacking).toBeHidden();
  await page.getByText('Missing something you asked for · 1').click();
  await expect(lacking).toBeVisible();
  await expect(page.getByText('FastAPI: not mentioned')).toBeVisible();
});

test('an explanation keeps weak evidence apart from what backs the match up', async ({ page }) => {
  const explanation = {
    verdict: 'Your Python work fits; Kubernetes is the part to build.',
    strengths: [{ requirement: 'Python', resume_quote: 'Built payment APIs in Python', source: 'Engineer at Acme', evidence: 'moderate' }],
    weak: [
      { requirement: 'Kubernetes', resume_quote: 'Completed a Kubernetes workshop', source: 'Engineer at Acme', how_to_close: 'Run a small cluster' },
      { requirement: 'Docker', resume_quote: null, source: null, how_to_close: null },
    ],
    gaps: [],
  };
  await page.route(/\/explanation$/, (route) => route.fulfill({
    headers: { 'access-control-allow-origin': '*' }, contentType: 'text/event-stream',
    body: `data: ${JSON.stringify({ type: 'complete', explanation, dropped: 0, cached: true })}\n\n`,
  }));
  await page.goto('/searches');
  await page.getByRole('link', { name: 'Backend Engineer' }).click();
  const card = page.locator('.job-card').first();
  await card.getByRole('button', { name: 'Why this match?' }).click();

  await expect(card.locator('section', { hasText: 'What backs it up' })).toContainText('Moderate evidence');
  const weak = card.locator('section', { hasText: 'Mentioned, but weak' });
  await expect(weak).toContainText('Completed a Kubernetes workshop');
  await expect(weak).toContainText("It's in your skills list, but no job or project shows it.");
  await expect(card.locator('section', { hasText: 'What backs it up' })).not.toContainText('Kubernetes');
});

test('an explanation whose connection closes early offers to try again', async ({ page }) => {
  const headers = { 'access-control-allow-origin': '*' };
  const explanation = { verdict: 'Your Python work fits.', strengths: [], weak: [], gaps: [] };
  const replies = [
    { type: 'status', message: 'Double-checking 2 more points...' },
    { type: 'complete', explanation, dropped: 0, cached: false },
  ];
  await page.route(/\/explanation$/, (route) => {
    if (route.request().method() === 'OPTIONS') {
      return route.fulfill({ status: 204, headers: { ...headers, 'access-control-allow-headers': '*' } });
    }
    return route.fulfill({ headers, contentType: 'text/event-stream', body: `data: ${JSON.stringify(replies.shift())}\n\n` });
  });
  await page.goto('/searches');
  await page.getByRole('link', { name: 'Backend Engineer' }).click();
  const card = page.locator('.job-card').first();
  await card.getByRole('button', { name: 'Why this match?' }).click();

  await expect(card.getByText('The connection was lost.')).toBeVisible();
  await expect(card.getByText('Double-checking')).toBeHidden();
  await card.getByRole('button', { name: 'Try again' }).click();
  await expect(card.getByText('Your Python work fits.')).toBeVisible();
});

test('"Not for me" asks why, and a place can be skipped now or always', async ({ page }) => {
  const headers = { 'access-control-allow-origin': '*', 'access-control-allow-headers': '*', 'access-control-allow-methods': '*' };
  let resumed: Record<string, unknown> | null = null;
  let remembered: Record<string, unknown>[] = [];
  await page.route(/\/api\/(jobs\/(feedback|resume)|preferences)/, (route) => {
    const request = route.request();
    const answer = (json: unknown) => route.fulfill({ headers, json });
    if (new URL(request.url()).pathname.startsWith('/src/')) return route.continue();
    if (request.method() === 'OPTIONS') return route.fulfill({ status: 204, headers });
    const path = new URL(request.url()).pathname;
    if (path.endsWith('/feedback')) {
      const isPlace = request.postDataJSON().reason === 'location';
      return answer({ applied: false, offer: isPlace ? { kind: 'avoid_location', options: ['Pune'], value: null, currency: null, this_search: true } : null });
    }
    if (path.endsWith('/resume')) {
      resumed = request.postDataJSON();
      return answer({ session_id: null, reply: 'Updated.' });
    }
    if (request.method() === 'POST') {
      remembered = [{ id: 1, currency: null, on: true, from_job: { title: 'Backend Engineer', company: 'Northwind' }, ...request.postDataJSON() }];
      return answer(remembered[0]);
    }
    if (request.method() === 'PATCH') {
      remembered = [{ ...remembered[0], ...request.postDataJSON() }];
      return answer(remembered[0]);
    }
    if (request.method() === 'DELETE') {
      remembered = [];
      return route.fulfill({ status: 204, headers });
    }
    return answer({ preferences: remembered, suggestions: [{ kind: 'avoid_company', value: 'Acme', count: 2 }] });
  });

  await page.goto('/searches');
  await page.getByRole('link', { name: 'Backend Engineer' }).click();
  const [first, second] = [page.locator('.job-card').first(), page.locator('.job-card').nth(1)];

  await first.getByRole('button', { name: 'Not a good match' }).click();
  await first.getByRole('button', { name: 'Wrong location' }).click();
  await expect(first.getByText('Skip jobs in Pune?')).toBeVisible();
  await first.getByRole('button', { name: 'This search' }).click();
  await page.getByRole('button', { name: 'Update the list' }).click();
  await expect.poll(() => resumed).toMatchObject({ rerank: true, updated_preferences: { avoid_locations: ['Pune'] } });

  // The second was passed on before, without a reason
  await second.getByRole('button', { name: 'Say why' }).click();
  await second.getByRole('button', { name: 'Wrong location' }).click();
  await second.getByRole('button', { name: 'Always' }).click();
  await second.getByRole('link', { name: 'What I remember' }).click();

  await expect(page.getByText('You passed on 2 jobs there')).toBeVisible();
  await expect(page.getByRole('heading', { name: 'Skip jobs in Pune' })).toBeVisible();
  await expect(page.getByText('From “Backend Engineer at Northwind”')).toBeVisible();
  await page.getByRole('button', { name: 'Edit “Skip jobs in Pune”' }).click();
  await page.getByRole('textbox').fill('Delhi');
  await page.getByRole('button', { name: 'Save' }).click();
  await page.getByRole('button', { name: 'Turn off “Skip jobs in Delhi”' }).click();
  await expect(page.getByText('Turned off')).toBeVisible();
  await page.getByRole('button', { name: 'Delete “Skip jobs in Delhi”' }).click();
  await expect(page.getByText('Nothing yet.')).toBeVisible();
});
