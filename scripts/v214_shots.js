// v2.1.4 screenshots and checks: the weight popover of Hồ sơ detail on the sheet scripts/v214_walkthrough.py built.
//   node scripts/v214_shots.js <base url> <out folder> <sheet id>
// Needs `playwright` and `axe-core` for Node on NODE_PATH.
const { chromium } = require("playwright");
const [base, out, sheet] = process.argv.slice(2);
const SIZES = { 1280: { width: 1280, height: 900 }, 390: { width: 390, height: 844 } };
let failures = 0;
const check = (cond, msg) => { if (!cond) failures += 1; console.log(`${cond ? "ok  " : "FAIL"} ${msg}`); };

async function axe(page, label) {
  await page.addScriptTag({ path: require.resolve("axe-core") });
  const bad = await page.evaluate(async () => {
    const r = await axe.run(document, { resultTypes: ["violations"] });
    return r.violations.filter((v) => ["serious", "critical"].includes(v.impact)).map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`);
  });
  check(bad.length === 0, `axe ${label}: ${bad.length ? bad.join("; ") : "0 serious or critical"}`);
}

async function open(page, size, rowNumber) {
  const cell = page.locator(`tbody tr:nth-child(${rowNumber}) td.wc [data-wc]`);
  await cell.scrollIntoViewIfNeeded();
  if (size === "390") await cell.tap(); else await cell.click();
  await page.waitForSelector(".wc__pop:not([hidden])");
  const pop = await page.$eval(".wc__pop:not([hidden])", (el) => [...el.querySelectorAll("p")].map((p) => p.textContent.replace(/\s+/g, " ").trim()));
  const rect = await page.$eval(".wc__pop:not([hidden])", (el) => { const r = el.getBoundingClientRect(); return [r.left, r.right, r.top, r.bottom, r.height]; });
  check(rect[0] >= 0 && rect[1] <= SIZES[size].width && rect[2] >= 0 && rect[3] <= SIZES[size].height, `${size} row ${rowNumber} popover inside the window ${rect.map(Math.round)}`);
  return pop;
}

(async () => {
  const browser = await chromium.launch();
  for (const size of Object.keys(SIZES)) {
    const context = await browser.newContext({ viewport: SIZES[size], hasTouch: size === "390" });
    const page = await context.newPage();
    await page.goto(`${base}/login`);
    await page.fill("#username", "lan");
    await page.fill("#password", "walkthrough");
    await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
    await page.goto(`${base}/office/sheets/${sheet}`);
    await page.waitForSelector("td.wc");
    await page.evaluate(() => document.fonts.ready);
    const shown = await page.$$eval("td.wc .status-text", (els) => els.map((e) => e.textContent.replace(/\s+/g, " ").trim()));
    check(shown.join("|") === "OK|OK|OK|OK|Lệch cân|KH thiếu số mét|KH chưa rõ", `${size} labels: ${shown.join(" | ")}`);
    await page.screenshot({ path: `${out}/sheet-${size}.png`, fullPage: false });
    await axe(page, `${size} sheet page`);

    const ok = await open(page, size, 2);
    check(JSON.stringify(ok) === JSON.stringify(["Kế hoạch 0,0244 kg/m × 3190 m = 77,8 kg", "Thực tế 78,6 kg", "KHSX 12.26 · dòng 12"]), `${size} ok popover: ${ok.join(" / ")}`);
    await page.screenshot({ path: `${out}/popover-ok-${size}.png`, fullPage: false });
    await page.keyboard.press("Escape");

    const over = await open(page, size, 5);
    check(JSON.stringify(over) === JSON.stringify(["Kế hoạch 0,0244 kg/m × 3190 m = 77,8 kg", "Thực tế 70,0 kg", "Thiếu 7,8 kg", "KHSX 12.26 · dòng 12"]), `${size} over popover: ${over.join(" / ")}`);
    await page.screenshot({ path: `${out}/popover-over-${size}.png`, fullPage: false });
    await page.keyboard.press("Escape");

    const none = await open(page, size, 6);
    check(JSON.stringify(none) === JSON.stringify(["KHSX 12.26 · dòng 15"]), `${size} no-metres popover: ${none.join(" / ")}`);
    await page.screenshot({ path: `${out}/popover-no-metres-${size}.png`, fullPage: false });
    await context.close();
  }
  await browser.close();
  if (failures) { console.log(`${failures} check(s) failed`); process.exit(1); }
})().catch((error) => { console.error(error); process.exit(1); });
