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

const toasts = (page) => page.evaluate(() => {
  window.hascUI.toast("Đã giữ số in.", "success");
  window.hascUI.toast("Mất kết nối tới máy chủ. Chưa lưu được.", "error");
});

// True when the topmost element at the centre of the control is the control itself (or inside it).
const tappable = (page, selector) => page.locator(selector).first().evaluate((el) => {
  const box = el.getBoundingClientRect();
  const hit = document.elementFromPoint(box.left + box.width / 2, box.top + box.height / 2);
  return { tappable: !!hit && el.contains(hit), covered_by: hit && !el.contains(hit) ? hit.className || hit.tagName : null, y: Math.round(box.top + box.height / 2) };
});

async function assertTappable(page, label, selector) {
  const result = await tappable(page, selector);
  console.log(`hit test ${label}: ${JSON.stringify(result)}`);
  if (!result.tappable) throw new Error(`${label} is covered by ${result.covered_by}`);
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
    await toasts(page);
    await page.waitForTimeout(400);
    console.log(`toasts at ${size}: ${JSON.stringify(await page.evaluate(() => { const r = document.querySelector(".toast-region").getBoundingClientRect(); return { top: Math.round(r.top), bottom: Math.round(r.bottom) }; }))}`);
    if (size === "375") {
      await assertTappable(page, "Menu with toasts, Kế hoạch", ".menu-toggle-btn");
      await assertTappable(page, "Tải lên with toasts, Kế hoạch", "form[action='/office/plans/upload'] button[type=submit]");
    }
    await page.screenshot({ path: `${out}/upload-plans-toasts-${size}.png` });
    await page.goto(`${base}/office/sheets/${sheetId}`);
    await page.click("#tab-info");
    await page.locator("#correction-file").scrollIntoViewIfNeeded();
    await shot(page, `correction-empty-${size}`);
    await page.locator("#correction-file").setInputFiles(workbook);
    await shot(page, `correction-chosen-${size}`);
    await office.context.close();

    const boss = await login(browser, size, "lan");
    await boss.page.goto(`${base}/office/upload`);
    await boss.page.waitForSelector("#submit-btn");
    await toasts(boss.page);
    await boss.page.waitForTimeout(400);
    if (size === "375") {
      console.log(`bars: ${JSON.stringify(await boss.page.evaluate(() => ({ topbarBottom: Math.round(document.querySelector(".app-topbar").getBoundingClientRect().bottom), toastTop: Math.round(document.querySelector(".toast-region").getBoundingClientRect().top) })))}`);
      await assertTappable(boss.page, "Menu with toasts, operator page", ".menu-toggle-btn");
      await boss.page.locator("#submit-btn").scrollIntoViewIfNeeded();
      await assertTappable(boss.page, "Gửi with toasts, operator page (office frame)", "#submit-btn");
      await boss.page.evaluate(() => { const b = document.getElementById("submit-btn").getBoundingClientRect(); window.scrollBy(0, b.top + b.height / 2 - (window.innerHeight - 32)); });
      await assertTappable(boss.page, "Gửi with toasts, operator page, button 32 px above the bottom edge", "#submit-btn");
      await boss.page.screenshot({ path: `${out}/upload-operator-toasts-${size}.png` });
    }
    await boss.context.close();

    const op = await login(browser, size, "tho");
    await op.page.goto(`${base}/`);
    await op.page.waitForSelector("#submit-btn");
    await toasts(op.page);
    await op.page.waitForTimeout(400);
    if (size === "375") {
      await assertTappable(op.page, "Tài khoản with toasts, operator frame", ".site-nav a");
      console.log(`bars: ${JSON.stringify(await op.page.evaluate(() => ({ siteHeaderBottom: Math.round(document.querySelector(".site-header").getBoundingClientRect().bottom), toastTop: Math.round(document.querySelector(".toast-region").getBoundingClientRect().top) })))}`);
      await op.page.locator("#submit-btn").scrollIntoViewIfNeeded();
      await assertTappable(op.page, "Gửi with toasts, operator (own frame)", "#submit-btn");
    }
    await op.page.evaluate(() => document.querySelectorAll(".toast").forEach((t) => t.remove()));
    await shot(op.page, `operator-empty-${size}`);
    await op.page.locator("input[name=file_front_saved]").setInputFiles(workbook);
    await shot(op.page, `operator-chosen-${size}`);
    await op.context.close();
  }
  await browser.close();
})().catch((error) => { console.error(error); process.exit(1); });
