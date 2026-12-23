import { expect, test } from '@playwright/test';

const SCREENS: [path: string, title: string][] = [
  ['/', 'Today’s Risk'],
  ['/scorecard', 'Scorecard'],
  ['/alerts', 'Alerts'],
  ['/morning-brief', 'Morning Brief'],
  ['/validation', 'Validation'],
  ['/pipeline', 'Pipeline'],
  ['/ai-analyst', 'AI Analyst'],
  ['/stress-test', 'Stress Test'],
  ['/loan-book', 'Loan Book'],
];

const heading = (name: string) => ({ name, level: 1, exact: true }) as const;

test('every address opens its screen without errors', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (e) => errors.push(e.message));
  for (const [path, title] of SCREENS) {
    await page.goto(path);
    await expect(page.getByRole('heading', heading(title)).last()).toBeVisible();
  }
  expect(errors).toEqual([]);
});

test('refresh and back keep the screen, ticker and filters', async ({ page }) => {
  await page.goto('/scorecard?level=E');
  const rows = page.locator('[data-panel-id="scorecard"] tbody tr, .scr tbody tr');
  await expect(rows.first()).toBeVisible();
  const count = await rows.count();
  await expect(rows.locator('.tier-badge:not(.tier-E)')).toHaveCount(0);
  await rows.first().locator('.ticker').click();
  await expect(page).toHaveURL(/\/ticker\/[A-Z0-9]+$/);
  const url = page.url();
  await page.reload();
  expect(page.url()).toBe(url);
  await expect(page.locator('main select').first()).toHaveValue(url.split('/').pop()!);
  await page.goBack();
  await expect(page).toHaveURL(/\/scorecard\?level=E$/);
  await expect(rows).toHaveCount(count);
});

test('an unknown address opens the first screen, an unknown ticker says so', async ({ page }) => {
  await page.goto('/no-such-screen');
  await expect(page).toHaveURL(/:\d+\/$/);
  await page.goto('/ticker/ZZZ');
  await expect(page.getByText(/ZZZ is not in/)).toBeVisible();
});
