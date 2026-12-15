// Print-preview PDFs and sheet screenshots of the blank print pages, from a running demo site (scripts/ui_seed.py).
//   node scripts/forms_evidence.js <base url> <pdf folder> <sheet folder>
// Each PDF is what Chromium prints with the page's own @page rule; the page count is printed so a sheet that spills onto
// a second paper shows up. The sheet screenshots feed scripts/forms_previews.py, which makes the library previews.
const { chromium } = require("playwright");
const fs = require("fs");
const [base, pdfDir, sheetDir] = process.argv.slice(2);
const FORMS = ["bao-cao-may-thoi", "bao-cao-san-xuat-ngay", "thong-tin-hat-dau-vao", "bao-cao-may-thoi-cu", "gui-anh-zalo"];

(async () => {
  fs.mkdirSync(pdfDir, { recursive: true });
  fs.mkdirSync(sheetDir, { recursive: true });
  const browser = await chromium.launch();
  const context = await browser.newContext({ viewport: { width: 1400, height: 1000 }, deviceScaleFactor: 2 });
  const page = await context.newPage();
  await page.goto(`${base}/login`);
  await page.fill("#username", "minh"); await page.fill("#password", "walkthrough");
  await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
  for (const slug of FORMS) {
    await page.goto(`${base}/office/forms/${slug}`);
    await page.evaluate(() => document.fonts.ready);
    await page.locator(".sheet").first().screenshot({ path: `${sheetDir}/${slug}.png` });
    await page.pdf({ path: `${pdfDir}/${slug}.pdf`, preferCSSPageSize: true, printBackground: true });
    console.log(`${slug}: ${await page.locator(".sheet").count()} sheet(s)`);
  }
  await page.goto(`${base}/ai/zalo/qr-poster`);
  await page.evaluate(() => document.fonts.ready);
  await page.locator(".poster").screenshot({ path: `${sheetDir}/zalo-qr-poster.png` });
  await page.pdf({ path: `${pdfDir}/zalo-qr-poster.pdf`, preferCSSPageSize: true, printBackground: true });
  await browser.close();
})().catch((error) => { console.error(error); process.exit(1); });
