// v2.1.5 gate-turn R2 screenshots: the sheet page with the date warning and Đã đúng, at 1280 and 390, and after pressing it.
//   node scripts/gate_turn_shots.js <base url> <out folder> <sheet id>
const { chromium } = require("playwright");
const [base, out, sheet] = process.argv.slice(2);
const SIZES = { 1280: { width: 1280, height: 900 }, 390: { width: 390, height: 844 } };
let failures = 0;
const check = (cond, msg) => { if (!cond) failures += 1; console.log(`${cond ? "ok  " : "FAIL"} ${msg}`); };

(async () => {
  const browser = await chromium.launch();
  for (const size of Object.keys(SIZES)) {
    // a fresh sheet state per size: the first run presses the button, so reopen the warning by using a new context only for shots
    const context = await browser.newContext({ viewport: SIZES[size], hasTouch: size === "390" });
    const page = await context.newPage();
    await page.goto(`${base}/login`);
    await page.fill("#username", "lan");
    await page.fill("#password", "walkthrough");
    await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
    await page.goto(`${base}/office/sheets/${sheet}`);
    const alert = page.locator(".alert--warn");
    await alert.waitFor();
    const button = alert.getByRole("button", { name: "Đã đúng" });
    check(await button.count() === 1, `${size} Đã đúng button in the warning`);
    const box = await alert.boundingBox();
    const b = await button.boundingBox();
    check(b.x >= 0 && b.x + b.width <= SIZES[size].width && b.y >= box.y && b.y + b.height <= box.y + box.height + 1, `${size} button inside the alert and the window`);
    console.log(`${size} alert text: ${(await alert.innerText()).replace(/\s+/g, " ")}`);
    await page.screenshot({ path: `${out}/date-warning-${size}.png`, fullPage: false });
    if (size === "1280") {
      await Promise.all([page.waitForNavigation(), button.click()]);
      check(await page.locator(".alert--warn").count() === 0, "warning gone after Đã đúng");
      await page.screenshot({ path: `${out}/date-confirmed-${size}.png`, fullPage: false });
    }
    await context.close();
  }
  await browser.close();
  if (failures) process.exit(1);
})();
