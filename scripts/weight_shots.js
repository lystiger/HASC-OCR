// Screenshots of Hồ sơ detail with the data scripts/weight_walkthrough.py built. Run through that script.
const { chromium } = require("playwright");

const [base, out, sheet] = process.argv.slice(2);
const SIZES = { "1280": { width: 1280, height: 900 }, "390": { width: 390, height: 844 } };

async function login(browser, size) {
  const context = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1, hasTouch: size === "390" });
  const page = await context.newPage();
  await page.goto(`${base}/login`);
  await page.fill("#username", "lan");
  await page.fill("#password", "walkthrough");
  await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
  return { context, page };
}

(async () => {
  const browser = await chromium.launch();
  for (const size of Object.keys(SIZES)) {
    const { context, page } = await login(browser, size);
    await page.goto(`${base}/office/sheets/${sheet}`);
    await page.waitForSelector("td.wc");
    const labels = await page.$$eval("td.wc .status-text", (els) => els.map((e) => e.textContent.replace(/\s+/g, " ").trim()));
    console.log(`${size}: ${labels.length} rows`, JSON.stringify(labels));
    await page.screenshot({ path: `${out}/hoso-${size}.png`, fullPage: true });
    // the numbers behind a status open on tap (and on hover with a mouse)
    const target = page.locator("td.wc[data-weight='over_limit'] [data-wc]").first();
    await target.scrollIntoViewIfNeeded();
    if (size === "390") await target.tap(); else await target.click();
    await page.waitForSelector(".wc__pop:not([hidden])");
    await page.screenshot({ path: `${out}/hoso-popover-${size}.png`, fullPage: false });
    const pop = await page.$eval(".wc__pop:not([hidden])", (el) => el.textContent.replace(/\s+/g, " ").trim());
    console.log(`${size}: popover: ${pop}`);
    const rect = await page.$eval(".wc__pop:not([hidden])", (el) => { const r = el.getBoundingClientRect(); return [r.left, r.right, r.top, r.bottom]; });
    if (rect[0] < 0 || rect[1] > SIZES[size].width || rect[2] < 0 || rect[3] > SIZES[size].height) throw new Error(`popover leaves the viewport: ${rect}`);
    await context.close();
  }
  await browser.close();
})().catch((error) => { console.error(error); process.exit(1); });
