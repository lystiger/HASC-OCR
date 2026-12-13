// Full-page screenshots of every page at 375 and 1440 px. node shots.js <base url> <out dir> [chromium path]
// Needs `playwright` on NODE_PATH. Data from seed.py.
const { chromium } = require("playwright");
const [base, out, exe] = process.argv.slice(2);
const SIZES = { "375": { width: 375, height: 812 }, "1440": { width: 1440, height: 900 } };
const PAGES = {
  minh: ["/office", "/office/sheets/1", "/office/sheets/2", "/office/sheets/3", "/office/sheets/6", "/office/upload",
         "/office/forms", "/office/plans", "/office/plans/1", "/office/plans/4#line-41", "/ai/zalo/qr-poster",
         "/ai", "/admin/accounts", "/admin/accounts/history", "/account",
         "/change-password"],
  an: ["/operator"],
  "": ["/login", "/forgot-password"],
};
(async () => {
  const browser = await chromium.launch(exe ? { executablePath: exe } : {});
  for (const [size, viewport] of Object.entries(SIZES)) {
    for (const [user, paths] of Object.entries(PAGES)) {
      const context = await browser.newContext({ viewport, deviceScaleFactor: 1 });
      const page = await context.newPage();
      if (user) {
        await page.goto(`${base}/login`);
        await page.fill("#username", user); await page.fill("#password", "walkthrough");
        await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
      }
      for (const p of paths) {
        await page.setViewportSize(viewport);
        await page.goto(base + p); await page.mouse.move(1, 1); await page.waitForTimeout(600);
        const name = (p.replace(/#.*/, (h) => "-" + h.slice(1)).replace(/\//g, "_").replace(/^_/, "") || "root") + `-${size}`;
        // The sidebar and top bar are fixed: a tall window shows them whole, where a full-page capture would stop them
        // after the first screen. The review page fills its window, so it keeps the normal one.
        const tall = await page.evaluate(() => document.documentElement.scrollHeight);
        if (!p.startsWith("/office/sheets/")) { await page.setViewportSize({ width: viewport.width, height: Math.max(tall, viewport.height) }); await page.waitForTimeout(200); }
        await page.screenshot({ path: `${out}/${name}.png`, fullPage: true });
        console.log(name);
      }
      await context.close();
    }
  }
  await browser.close();
})();
