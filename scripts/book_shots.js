// Screenshots, axe, keyboard and no-JavaScript checks of the office screen's period form (spec v2.1.2, acceptance 9),
// from a running demo site built by scripts/ui_seed.py. Demo data only.
//   node scripts/book_shots.js <base url> <out folder> [chromium path]
// Needs `playwright` and `axe-core` for Node on NODE_PATH.
const { chromium } = require("playwright");
const fs = require("fs");
const [base, out, exe] = process.argv.slice(2);
const SIZES = { 1280: { width: 1280, height: 900 }, 390: { width: 390, height: 844 } };
let failures = 0;
const ok = (msg) => console.log(`ok   ${msg}`);
const fail = (msg) => { failures += 1; console.log(`FAIL ${msg}`); };
const check = (cond, msg) => (cond ? ok(msg) : fail(msg));

async function login(context, page) {
  await page.goto(`${base}/login`);
  await page.fill("#username", "lan");
  await page.fill("#password", "walkthrough");
  await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
}

async function axe(page, label) {
  await page.addScriptTag({ path: require.resolve("axe-core") });
  const bad = await page.evaluate(async () => {
    const r = await axe.run(document, { resultTypes: ["violations"] });
    return r.violations.filter((v) => ["serious", "critical"].includes(v.impact)).map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`);
  });
  check(bad.length === 0, `axe ${label}: ${bad.length ? bad.join("; ") : "0 serious or critical"}`);
}

(async () => {
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch(exe ? { executablePath: exe } : {});
  const month = new Date().toISOString().slice(0, 7);
  for (const [size, viewport] of Object.entries(SIZES)) {
    const context = await browser.newContext({ viewport, hasTouch: size === "390", acceptDownloads: true });
    const page = await context.newPage();
    await login(context, page);
    await page.goto(`${base}/office`);
    await page.evaluate(() => document.fonts.ready);
    await page.mouse.move(0, 0);
    await page.screenshot({ path: `${out}/office-${size}.png`, fullPage: false });
    await axe(page, `${size} /office`);

    // keyboard: the period form is reachable in order, and arrow keys move between the three choices
    await page.locator("#book-date-text, #book-date").first().focus();
    const order = [];
    for (let i = 0; i < 12; i++) {
      await page.keyboard.press("Tab");
      const label = await page.evaluate(() => {
        const el = document.activeElement;
        return el && el.closest(".office-book") ? (el.name || el.id || el.tagName) + (el.type === "radio" ? `=${el.value}` : "") : "";
      });
      if (label) order.push(label);
    }
    check(order.join(" > ").startsWith("period=day") && order.some((x) => x === "BUTTON"), `${size} keyboard reaches the period form: ${order.join(" > ")}`);
    await page.locator('input[name="period"][value="day"]').focus();
    await page.keyboard.press("ArrowRight");
    check(await page.locator('input[name="period"][value="week"]').isChecked(), `${size} arrow key moves to Tuần`);
    await page.waitForTimeout(300);
    await page.screenshot({ path: `${out}/office-week-focus-${size}.png`, fullPage: false });
    const ring = await page.evaluate(() => { const s = getComputedStyle(document.activeElement.nextElementSibling); return s.outlineStyle + " " + s.outlineWidth; });
    check(/solid 2px/.test(ring), `${size} the focused segment has a 2px focus ring (${ring})`);
    await page.locator('input[name="period"][value="month"]').check({ force: true });
    await page.mouse.move(0, 0);
    await page.waitForTimeout(300);  // the segment colour fades for 70 ms
    await page.locator(".office-book").screenshot({ path: `${out}/period-month-${size}.png` });
    check(await page.locator("#book-year").isVisible() && await page.locator("#book-month").isVisible() && !(await page.locator("#book-date-text, #book-date").first().isVisible()), `${size} Tháng shows the year and month selects only`);
    const years = await page.locator("#book-year option").evaluateAll((os) => os.map((o) => o.value));
    check(years.includes("2023") && years[0] === String(new Date().getFullYear()), `${size} Năm runs from ${years[0]} down to ${years[years.length - 1]}, the oldest sheet`);
    check((await page.locator("#book-month option").count()) === 12, `${size} Tháng lists 1 to 12`);
    await page.locator('input[name="period"][value="week"]').check({ force: true });

    // Tuần for today: the count page
    const [response] = await Promise.all([page.waitForNavigation(), page.click('.office-book button[type="submit"]')]);
    const url = new URL(page.url());
    check(url.pathname === "/office/book" && url.searchParams.get("period") === "week", `${size} the form sends a plain GET to ${url.pathname}${url.search}`);
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: `${out}/result-count-${size}.png`, fullPage: false });
    await axe(page, `${size} result with count`);
    const text = (await page.locator(".book-result__count").innerText()).replace(/\s+/g, " ");
    const count = Number((/(\d+) biểu mẫu chưa xác nhận/.exec(text) || [])[1]);
    check(count > 0, `${size} the page says "${text}"`);
    const download = page.locator('a[download]');
    check(await download.count() === 1, `${size} one download link next to the warning (warn, never block)`);
    const [file] = await Promise.all([page.waitForEvent("download"), download.click()]);
    check(/^bao-cao-tuan-\d{4}-\d{2}-\d{2}-ban-in\.xlsx$/.test(file.suggestedFilename()), `${size} the download is named ${file.suggestedFilename()}`);

    // Hồ sơ link: lists exactly the sheets the count counted
    await page.click(".book-result__count a");
    await page.waitForSelector("tbody tr, .office-empty");
    await page.evaluate(() => document.fonts.ready);
    const listed = await page.locator(".sheet-table tbody tr").count();
    check(listed === count, `${size} Hồ sơ for the period lists ${listed} sheet(s), the count said ${count}`);
    check(await page.locator(".office-period").innerText().then((t) => /^Kỳ \d{2}\/\d{2}\/\d{4} – \d{2}\/\d{2}\/\d{4}$/.test(t.trim())), `${size} Hồ sơ names the period`);
    await page.evaluate(() => { document.querySelector(".office-table-card").scrollIntoView(); window.scrollBy(0, -72); });
    await page.screenshot({ path: `${out}/hoso-period-${size}.png`, fullPage: false });
    await axe(page, `${size} Hồ sơ for a period`);

    // the oldest month with a sheet downloads straight away
    await page.goto(`${base}/office`);
    await page.locator('input[name="period"][value="month"]').check({ force: true });
    await page.selectOption("#book-year", "2023");
    await page.selectOption("#book-month", "2");
    await page.mouse.move(0, 0);
    await page.waitForTimeout(300);
    await page.locator(".office-book").screenshot({ path: `${out}/period-old-month-${size}.png` });
    const [old] = await Promise.all([page.waitForEvent("download"), page.click('.office-book button[type="submit"]')]);
    check(old.suggestedFilename() === "bao-cao-thang-2023-02-ban-in.xlsx", `${size} Tháng 2 of 2023 downloads ${old.suggestedFilename()}`);

    // a month with nothing confirmed and nothing waiting: the message and a zero count, no download
    await page.goto(`${base}/office`);
    await page.locator('input[name="period"][value="month"]').check({ force: true });
    await page.selectOption("#book-year", "2023");
    await page.selectOption("#book-month", "3");
    await page.click('.office-book button[type="submit"]');
    check((await page.locator(".book-result__empty").innerText()).trim() === "Chưa có biểu mẫu đã xác nhận trong kỳ này", `${size} an empty month says so`);
    check((await page.locator(".book-result__count").innerText()).replace(/\s+/g, " ").startsWith("0 biểu mẫu chưa xác nhận"), `${size} an empty month shows 0 biểu mẫu chưa xác nhận`);
    check(await page.locator("a[download]").count() === 0, `${size} an empty month has no download`);
    await page.screenshot({ path: `${out}/result-empty-${size}.png`, fullPage: false });
    await axe(page, `${size} empty period`);
    await context.close();
  }

  // without JavaScript: the whole flow is plain forms and links
  const plain = await browser.newContext({ viewport: SIZES[1280], javaScriptEnabled: false, acceptDownloads: true });
  const page = await plain.newPage();
  await page.goto(`${base}/login`);
  await page.fill("#username", "lan");
  await page.fill("#password", "walkthrough");
  await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
  await page.goto(`${base}/office`);
  check(await page.locator("#book-year").isVisible() && await page.locator("#book-month").isVisible() && await page.locator("#book-date").isVisible(), "no JavaScript: the date, year and month fields all show");
  await page.screenshot({ path: `${out}/office-nojs-1280.png`, fullPage: false });
  await page.locator('input[name="period"][value="month"]').check({ force: true });
  await page.selectOption("#book-year", month.slice(0, 4));
  await page.selectOption("#book-month", String(Number(month.slice(5))));
  await Promise.all([page.waitForNavigation(), page.click('.office-book button[type="submit"]')]);
  check(new URL(page.url()).pathname === "/office/book", "no JavaScript: Tháng submits to the count page");
  const text = (await page.locator(".book-result__count").innerText()).replace(/\s+/g, " ");
  check(/\d+ biểu mẫu chưa xác nhận/.test(text) && await page.locator('a[href^="/office?status=unconfirmed"]').count() === 1, `no JavaScript: the count page says "${text}" with the Hồ sơ link`);
  await page.screenshot({ path: `${out}/result-nojs-1280.png`, fullPage: false });
  const [file] = await Promise.all([page.waitForEvent("download"), page.click("a[download]")]);
  check(file.suggestedFilename() === `bao-cao-thang-${month}-ban-in.xlsx`, `no JavaScript: the download is named ${file.suggestedFilename()}`);
  await plain.close();

  await browser.close();
  console.log(failures ? `book shots: ${failures} problem(s)` : "book shots: no problems");
  process.exit(failures ? 1 : 0);
})().catch((error) => { console.error(error); process.exit(1); });
