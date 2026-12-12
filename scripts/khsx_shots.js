// Screenshots of the Kế hoạch page with the data scripts/khsx_walkthrough.py built. Run through that script.
const { chromium } = require("playwright");

const [base, out] = process.argv.slice(2);
const SIZES = { "1280": { width: 1280, height: 900 }, "390": { width: 390, height: 844 } };
const LONG_SIZES = { "1440": { width: 1440, height: 900 }, "390": { width: 390, height: 844 } };

async function login(browser, size, username) {
  const context = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1 });
  const page = await context.newPage();
  await page.goto(`${base}/login`);
  await page.fill("#username", username);
  await page.fill("#password", "walkthrough");
  await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
  return { context, page };
}

async function shot(page, name, selector) {
  if (selector) {
    await page.locator(selector).first().scrollIntoViewIfNeeded();
  }
  await page.screenshot({ path: `${out}/${name}.png`, fullPage: true });
}

(async () => {
  const browser = await chromium.launch();
  for (const size of Object.keys(SIZES)) {
    const { context, page } = await login(browser, size, "lan");
    await page.goto(`${base}/office/plans`);
    await shot(page, `list-${size}`);
    await page.goto(`${base}/office/plans/1`);
    await shot(page, `detail-${size}`);
    await page.goto(`${base}/office/plans/3`);
    await shot(page, `detail-failed-${size}`);
    await context.close();
    const admin = await login(browser, size, "minh");
    await admin.page.goto(`${base}/office/plans`);
    await shot(admin.page, `list-admin-${size}`);
    await admin.page.goto(`${base}/office/plans/2`);
    await shot(admin.page, `detail-withdrawn-admin-${size}`);
    await admin.context.close();
  }
  for (const [size, viewport] of Object.entries(LONG_SIZES)) {
    const context = await browser.newContext({ viewport, deviceScaleFactor: 1 });
    const page = await context.newPage();
    await page.goto(`${base}/login`);
    await page.fill("#username", "lan");
    await page.fill("#password", "walkthrough");
    await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
    await page.goto(`${base}/office/plans/4`);
    const width = await page.evaluate(() => document.documentElement.scrollWidth);
    console.log(`detail-longformula-${size}: scrollWidth ${width} (viewport ${viewport.width})`);
    if (width > viewport.width) throw new Error(`document scrolls sideways at ${viewport.width}px: ${width}px wide`);
    await shot(page, `detail-longformula-${size}`);
    await context.close();
  }
  await browser.close();
})().catch((error) => { console.error(error); process.exit(1); });
