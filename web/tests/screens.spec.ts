import { test, expect, type Page } from '@playwright/test';

/** Screens that need only the data bundle. The desk service is off here. */
test.beforeEach(async ({ page }) => {
  await page.route(/\/api\//, (route) => route.fulfill({ status: 503, contentType: 'application/json', body: '{"detail":"off"}' }));
});

/** Colour of the plot background, read from the canvas itself. */
const plotColour = (page: Page, host: string) =>
  page.locator(`${host} canvas`).first().evaluate((c: HTMLCanvasElement) => [...c.getContext('2d')!.getImageData(3, 3, 1, 1).data.slice(0, 3)].join(','));
const surface = (page: Page) =>
  page.evaluate(() => {
    const el = document.createElement('i');
    el.style.color = 'var(--surface)';
    document.body.append(el);
    const rgb = getComputedStyle(el).color.match(/\d+/g)!.slice(0, 3).join(',');
    el.remove();
    return rgb;
  });

for (const [path, host] of [['/', '.perf-canvas'], ['/ticker/FPT/price', '.sec-canvas'], ['/validation', '.val-canvas']] as const) {
  test(`the chart on ${path} follows the theme at once`, async ({ page }) => {
    await page.goto(path);
    const chart = page.locator(`${host} canvas`).first();
    await expect(chart).toBeVisible();
    const light = await surface(page);
    await expect.poll(() => plotColour(page, host)).toBe(light);
    await page.getByRole('button', { name: /Dark/i }).first().click();
    const dark = await surface(page);
    expect(dark).not.toBe(light);
    await expect.poll(() => plotColour(page, host)).toBe(dark);
    await page.getByRole('button', { name: /Light/i }).first().click();
    await expect.poll(() => plotColour(page, host)).toBe(light);
  });
}

test('the whole range stays on the chart after maximize and restore', async ({ page }) => {
  await page.goto('/');
  const host = page.locator('.perf-canvas');
  await expect(host.locator('canvas').first()).toBeVisible();
  /** Date under the pointer near the left edge of the plot. */
  const firstDate = async () => {
    const box = (await host.boundingBox())!;
    await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2);
    await page.mouse.move(box.x + 6, box.y + box.height / 2);
    return (await page.locator('.perf-date').textContent({ timeout: 2_000 }).catch(() => null)) ?? '';
  };
  await expect.poll(firstDate).toMatch(/\d{4}/);
  const before = await firstDate();
  await page.locator('[data-panel-id="perf_chart"] button[aria-label^="Maximize"]').click();
  await expect(page.locator('[role="dialog"]')).toBeVisible();
  await expect.poll(firstDate).toMatch(/\d{4}/);
  await page.keyboard.press('Escape');
  await expect(page.locator('[role="dialog"]')).toHaveCount(0);
  await expect.poll(firstDate).toBe(before);
});

test('a stress row on Today opens that scenario, named without raw codes', async ({ page }) => {
  await page.addInitScript(() => localStorage.clear());
  await page.goto('/');
  await page.getByRole('button', { name: /Customize/ }).click();
  await page.getByRole('checkbox', { name: /stress/i }).check();
  await page.keyboard.press('Escape');
  const panel = page.locator('[data-panel-id="stress"]');
  await expect(panel).toContainText('Broad market');
  await expect(panel).not.toContainText(/\bALL\b|Real Estate,Financials|floor lock 0/);
  await panel.locator('tbody tr', { hasText: 'crash replay' }).click();
  await expect(page).toHaveURL(/scenario=vn_crash/);
  await expect(page.locator('[data-panel-id="stress_scenarios"] tr.is-selected')).toContainText('crash replay');
});

test('search: SHOCK runs the stress test, Vietnamese accents and full codes work', async ({ page }) => {
  await page.goto('/');
  await expect(page.locator('.topbar')).toBeVisible();
  const palette = async (text: string) => {
    await page.keyboard.press('/');
    await page.locator('.cmdk-input').fill(text);
  };
  await palette('hòa phát');
  await expect(page.locator('.cmdk-dialog [cmdk-item]').first()).toContainText('HPG');
  await page.keyboard.press('Escape');
  await palette('SHOCK');
  await page.keyboard.press('Enter');
  await expect(page).toHaveURL(/\/stress/);

  await page.goto('/scorecard?q=' + encodeURIComponent('hòa phát'));
  await expect(page.locator('[data-panel-id="scorecard"] tbody tr')).toHaveCount(1);

  await page.goto('/');
  await page.getByRole('button', { name: 'Compare' }).click();
  await page.getByLabel('Add a ticker or index to the chart').pressSequentially('FPT');
  await expect(page.locator('.perf-legend')).toContainText('FPT');
  await expect(page.locator('.perf-legend')).not.toContainText('FTS');
});

test('alerts name the Scorecard suggestion, and the brief says when it was written', async ({ page }) => {
  await page.goto('/alerts');
  await expect(page.locator('body')).not.toContainText('Margin cut');
  await page.goto('/morning-brief');
  await expect(page.locator('.brf-lead')).toContainText(/written \d+ \w{3} at \d{2}:\d{2} ICT/);
  await expect(page.locator('.brf-lead')).not.toContainText(/declined −/);
});

test('the collapsed menu stays collapsed after a reload', async ({ page }) => {
  await page.goto('/');
  const width = async () => Math.round((await page.locator('.sidebar').boundingBox())!.width);
  const open = await width();
  await page.getByRole('button', { name: 'Demo workspace' }).click();
  await page.getByRole('menuitem', { name: 'Collapse menu' }).click();
  await expect.poll(width).toBeLessThan(open);
  await page.reload();
  await expect(page.locator('.topbar')).toBeVisible();
  expect(await width()).toBeLessThan(open);
});

test('no table is cut off beside the menu on a laptop', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 });
  await page.addInitScript(() => localStorage.clear());
  const cut = () =>
    page.evaluate(() =>
      [...document.querySelectorAll('main .table-wrap')]
        .filter((e) => e.clientWidth > 0 && e.scrollWidth > e.clientWidth + 1)
        .map((e) => `${e.closest('[data-panel-id]')?.getAttribute('data-panel-id')} ${e.scrollWidth}>${e.clientWidth}`)
    );
  for (const path of ['/scorecard', '/validation', '/marginability', '/stress-test', '/pipeline']) {
    await page.goto(path);
    await expect(page.locator('main table').first()).toBeVisible();
    expect(await cut(), path).toEqual([]);
  }
  await page.goto('/');
  const tops = await page.locator('main .stat-strip > *').evaluateAll((els) => els.map((e) => Math.round(e.getBoundingClientRect().top + e.getBoundingClientRect().height / 2)));
  expect(Math.max(...tops) - Math.min(...tops), 'the market strip is one line').toBeLessThan(4);
  await page.getByRole('button', { name: 'Demo workspace' }).click();
  await page.getByText('Compact Monitor').click();
  await expect(page.locator('[data-panel-id="indices"] table')).toBeVisible();
  await expect.poll(cut).toEqual([]);
});

test('the failed-check filter says how many rows it shows, in words', async ({ page }) => {
  await page.goto('/pipeline');
  const panel = page.locator('[data-panel-id="pipe_quarantine"]');
  const filter = panel.getByLabel('Failed check');
  await expect(filter).not.toContainText(/ohlc envelope/i);
  await filter.selectOption({ index: 1 });
  const rows = await panel.locator('tbody tr').count();
  await expect(panel).toContainText(new RegExp(`${rows} of (the newest )?\\d+`));
});

test('no alert shows a score that does not pass its own limit', async ({ page }) => {
  await page.goto('/alerts');
  await expect(page.locator('main tbody tr').first()).toBeVisible();
  const wrong = await page.locator('main tbody tr').evaluateAll((rows) =>
    rows.map((r) => (r as HTMLElement).innerText.replace(/\s+/g, ' ')).filter((t) => {
      const m = /Risk score ([\d.]+) Above ([\d.]+)/.exec(t);
      return m !== null && Number(m[1]) <= Number(m[2]);
    }));
  expect(wrong).toEqual([]);
});
