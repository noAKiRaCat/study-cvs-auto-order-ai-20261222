import { chromium } from 'playwright-core';
import fs from 'node:fs';
import assert from 'node:assert/strict';
const url = process.argv[2];
assert.match(url || '', /^http:\/\/127\.0\.0\.1:\d+$/, 'Run python -m analytics.check_console');
fs.mkdirSync('test-results', { recursive: true });
const browser = await chromium.launch({ channel: process.env.BROWSER_CHANNEL || 'chrome', headless: true });
const page = await browser.newPage({ viewport: { width: 1440, height: 1000 } });
page.setDefaultTimeout(6000);
const errors = [];
page.on('pageerror', (error) => {
  errors.push(error);
  console.error(error.message);
});
page.on('console', (msg) => {
  if (msg.type() === 'error') console.log(msg.text());
});
async function shot(name) {
  await page.waitForTimeout(1200);
  await page.screenshot({ path: 'test-results/' + name + '.png', fullPage: true });
}
try {
  await page.goto(url);
  const nav = async (name) => {
    await page.locator('nav a').filter({ hasText: name }).click();
    await page.locator('h1').filter({ hasText: name }).waitFor();
    await page.locator('.loading').waitFor({ state: 'hidden' });
  };
  const action = (name) => page.getByRole('button', { name, exact: true });
  const checkSaved = async (button) => {
    const response = page.waitForResponse(
      (r) => r.url().endsWith('/manage/orders') && r.request().method() === 'POST',
    );
    const update = page.waitForResponse((r) => r.url().includes('/manage/orders?day='));
    await button.click();
    assert.equal((await response).status(), 200);
    await update;
    await page.waitForTimeout(180);
  };
  await page.locator('.preview tbody tr').first().waitFor();
  await page.locator('.ring svg').waitFor();
  await shot('home');
  await page.getByLabel('选择门店').selectOption({ index: 2 });
  await page.locator('.loading').waitFor({ state: 'hidden' });
  assert.equal(await page.locator('.preview tbody tr').first().locator('td').nth(1).innerText(), '新橋南店');
  await page.getByLabel('选择门店').selectOption({ index: 0 });
  await page.locator('.loading').waitFor({ state: 'hidden' });
  await action('7 天').click();
  await page.locator('.loading').waitFor({ state: 'hidden' });
  await nav('销售与库存');
  await page.getByLabel('选择库存商品').selectOption({ index: 2 });
  await page.locator('.loading').waitFor({ state: 'hidden' });
  assert.equal(await page.locator('tbody tr').count(), 1);
  await shot('stock');
  await action('查看预测').click();
  await page.locator('.callout').waitFor();
  await shot('forecast');
  await nav('策略对比');
  await page.locator('.kpi.tint').waitFor();
  await shot('compare');
  await page.getByLabel('AI 增量投入').fill('0');
  await action('计算 ROI').click();
  await page.locator('.kpi.tint strong').filter({ hasText: '—' }).waitFor();
  await nav('Batch 监控');
  await shot('jobs');
  await action('详情').first().click();
  await page.locator('.dialog').waitFor();
  await page.keyboard.press('Escape');
  await nav('发注审核');
  await action('下一页').click();
  await action('上一页').click();
  await shot('orders');
  await page.getByLabel('最终发注量').first().fill('0');
  await checkSaved(action('保存').first());
  await page.reload();
  assert.equal(await page.getByLabel('最终发注量').first().inputValue(), '0');
  await action('详情').first().click();
  await shot('detail');
  await checkSaved(action('批准发注'));
  await page.locator('.orders .APPROVED').first().waitFor();
  await page.getByLabel('选择发注', { exact: true }).nth(1).check();
  await page.getByLabel('选择发注', { exact: true }).nth(2).check();
  await action('批量批准').click();
  await checkSaved(action('确认批准'));
  await page.reload();
  await page.locator('.orders .APPROVED').nth(2).waitFor();
  assert.equal(await page.locator('.orders .APPROVED').count(), 3);
  await nav('经营概览');
  await page.setViewportSize({ width: 390, height: 844 });
  await shot('mobile');
  await action('打开导航').click();
  await nav('策略对比');
  await shot('mobile-compare');
  assert.equal(await page.evaluate(() => document.documentElement.scrollWidth), 390);
  assert.equal(errors.length, 0);
  console.log(
    'PASS: six console views, charts, filters, saved zero, single and bulk approval, persistence and mobile navigation.',
  );
} catch (error) {
  await shot('failure');
  throw error;
} finally {
  await browser.close();
}
