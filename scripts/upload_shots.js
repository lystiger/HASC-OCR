// Screenshots of the three styled file pickers. Run through scripts/upload_shots.py.
const { chromium } = require("playwright");

const [base, out, workbook, sheetId] = process.argv.slice(2);
const SIZES = { "375": { width: 375, height: 812 }, "1440": { width: 1440, height: 900 } };

async function login(browser, size, username) {
  const context = await browser.newContext({ viewport: SIZES[size], deviceScaleFactor: 1 });
  const page = await context.newPage();
  await page.goto(`${base}/login`);
  await page.fill("#username", username);
  await page.fill("#password", "walkthrough");
  await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
  return { context, page };
}

const shot = (page, name) => page.screenshot({ path: `${out}/upload-${name}.png`, fullPage: true });

(async () => {
  const browser = await chromium.launch();
  for (const size of Object.keys(SIZES)) {
    const office = await login(browser, size, "lan");
    const { page } = office;
    await page.goto(`${base}/office/plans`);
    await shot(page, `plans-empty-${size}`);
    await page.locator("#plan-file").evaluate((input) => input.closest(".file-pick").dispatchEvent(new DragEvent("dragenter", { bubbles: true, cancelable: true })));
    await page.waitForTimeout(400);  // the hover colour fades in
    await shot(page, `plans-dragover-${size}`);
    await page.locator("#plan-file").setInputFiles(workbook);
    await shot(page, `plans-chosen-${size}`);
    await page.goto(`${base}/office/plans`);
    await page.click("form[action='/office/plans/upload'] button[type=submit]");
    await page.waitForSelector(".field-error");
    await shot(page, `plans-missing-${size}`);
    await page.goto(`${base}/office/plans`);
    await page.evaluate(() => { window.hascUI.toast("Đã giữ số in.", "success"); window.hascUI.toast("Mất kết nối tới máy chủ. Chưa lưu được.", "error"); });
    await page.waitForTimeout(400);
    const bar = await page.evaluate(() => { const t = document.querySelector(".toast-region").getBoundingClientRect(), m = document.querySelector(".menu-toggle-btn"); const b = m && m.getBoundingClientRect(); return { top: Math.round(t.top), bottom: Math.round(t.bottom), menuBottom: b ? Math.round(b.bottom) : null }; });
    console.log(`toasts at ${size}: ${JSON.stringify(bar)}`);
    if (bar.menuBottom && bar.top < bar.menuBottom + 4 && bar.menuBottom < 100) throw new Error("a toast covers the top bar");
    await page.screenshot({ path: `${out}/upload-plans-toasts-${size}.png` });
    await page.goto(`${base}/office/sheets/${sheetId}`);
    await page.click("#tab-info");
    await page.locator("#correction-file").scrollIntoViewIfNeeded();
    await shot(page, `correction-empty-${size}`);
    await page.locator("#correction-file").setInputFiles(workbook);
    await shot(page, `correction-chosen-${size}`);
    await office.context.close();

    const op = await login(browser, size, "tho");
    await op.page.goto(`${base}/`);
    await shot(op.page, `operator-empty-${size}`);
    await op.page.locator("input[name=file_front_saved]").setInputFiles(workbook);
    await shot(op.page, `operator-chosen-${size}`);
    await op.context.close();
  }
  await browser.close();
})().catch((error) => { console.error(error); process.exit(1); });
