// Optional browser regression test. With Playwright and its Chromium browser available,
// serve docs/ locally and run: node tools/landing/smoke.cjs http://127.0.0.1:8000/
const assert = require('node:assert/strict');
const { chromium } = require('playwright');

async function check(browser, width) {
  const page = await browser.newPage({ viewport: { width, height: 840 }, reducedMotion: 'reduce' });
  const errors = [];
  page.on('pageerror', error => errors.push(error.message));
  page.on('response', response => {
    if (response.status() >= 400) errors.push(response.url());
  });
  const select = lang => page.selectOption('#language', lang);
  const product = async (name, lang) => {
    await page.waitForSelector('html[lang="' + lang + '"] [data-page="' + name + '"]:visible');
    assert.equal(await page.locator('[data-page]:visible').count(), 1);
    assert.equal(await page.getAttribute('[aria-current="page"]', 'data-product'), name);
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth));
  };

  await page.goto(process.argv[2] || 'http://127.0.0.1:8000/');
  await product('task', 'ja');
  if (width < 800) {
    await page.click('.menu');
    await page.waitForSelector('#navigation:visible');
    await page.keyboard.press('Escape');
    assert.ok(await page.isHidden('#navigation'));
  }
  for (const layer of ['goal', 'outcomes', 'tasks']) {
    const label = '[data-t="task.' + layer + '"]';
    assert.equal(await page.textContent('.sequence ' + label), await page.textContent('#components ' + label));
  }
  await page.click('.assemble');
  await page.click('#retry');
  assert.equal(await page.textContent('#saved'), '100');
  assert.equal(await page.getAttribute('#csv-verdict', 'data-t'), 'csv.fail');
  assert.equal(await page.locator('.matrix .duplicate').count(), 1);
  assert.equal(await page.locator('.matrix .missing').count(), 1);
  await select('en');
  assert.equal(await page.getAttribute('.assemble', 'aria-pressed'), 'true');
  assert.match(await page.textContent('#csv-details'), /050.*051/);
  await page.click('#retry');
  assert.equal(await page.locator('.matrix .saved').count(), 100);
  assert.equal(await page.getAttribute('#csv-verdict', 'data-t'), 'csv.pass');
  await page.click('#handoff > summary');
  await page.click('[data-branch="fail"]');
  await page.click('#choices button:first-child');
  await page.click('#choices button');
  await page.click('[data-branch="pass"]');
  assert.equal(await page.textContent('#packet-node'), 'GATE-290');
  await page.check('[name="install"][value="claude"]');
  assert.match(await page.textContent('[data-install]:visible code'), /^claude plugin/);

  await page.click('[data-product="monitor"]');
  await product('monitor', 'en');
  await select('zh');
  // Changing the language replaced this entry. Back changes both query and fragment.
  await page.goBack();
  await product('task', 'en');
  await page.goForward();
  await product('monitor', 'zh-Hans');
  for (const [hour, count] of [['05', 1], ['07', 3], ['20', 4]]) {
    await page.click('[data-hour="' + hour + '"]');
    assert.equal(await page.locator('[data-time]:visible').count(), count);
    assert.equal(await page.textContent('#event-count'), String(count));
    assert.equal(await page.textContent('#excluded'), String(7 - count));
  }
  await page.click('#monitor-data a[href="#sidebar"]');
  await product('orca', 'zh-Hans');
  await page.reload();
  await product('orca', 'zh-Hans');
  assert.ok(await page.locator('#sidebar').evaluate(el => el.getBoundingClientRect().top < innerHeight));
  for (const view of ['quality', 'performance', 'report', 'monitor']) {
    await page.click('[data-view="' + view + '"]');
    assert.equal(await page.getAttribute('[data-note]:visible', 'data-note'), view);
    assert.equal(await page.getAttribute('[data-screen]:visible', 'data-screen'), view);
    await page.click('.screen');
    await page.locator('#zoom[open] img').evaluate(img => img.decode());
    await page.keyboard.press('Escape');
  }
  assert.deepEqual(errors, []);
  await page.close();
}

(async () => {
  const browser = await chromium.launch();
  try {
    for (const width of [390, 1366]) await check(browser, width);
  } finally {
    await browser.close();
  }
})().catch(error => {
  console.error(error);
  process.exitCode = 1;
});
