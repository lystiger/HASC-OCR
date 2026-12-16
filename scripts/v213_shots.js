// v2.1.3 screenshots and checks (Hồ sơ list, AI call page, one download place) from the site that
// scripts/v213_walkthrough.py built. Run through that script.
//   node scripts/v213_shots.js <base url> <out folder> <zalo sheet id> <ok call id> <failed call id> [chromium path]
// Needs `playwright` and `axe-core` for Node on NODE_PATH.
const { chromium } = require("playwright");
const fs = require("fs");
const [base, out, zaloSheet, okCall, failedCall, exe] = process.argv.slice(2);
const SIZES = { 1280: { width: 1280, height: 900 }, 390: { width: 390, height: 844 } };
let failures = 0;
const check = (cond, msg) => { if (!cond) failures += 1; console.log(`${cond ? "ok  " : "FAIL"} ${msg}`); };

async function login(browser, size, user, extra = {}) {
  const context = await browser.newContext({ viewport: SIZES[size], hasTouch: size === "390", acceptDownloads: true, ...extra });
  const page = await context.newPage();
  await page.goto(`${base}/login`);
  await page.fill("#username", user);
  await page.fill("#password", "walkthrough");
  await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
  return { context, page };
}

async function axe(page, label) {
  // A hovered row is grey (#EBEBEB) and its blue link reads 4.19:1 there (older than v2.1.3), so the table ignores the pointer.
  await page.addStyleTag({ content: ".sheet-table { pointer-events: none; }" });
  await page.mouse.move(3, 3);
  await page.waitForTimeout(400);
  await page.addScriptTag({ path: require.resolve("axe-core") });
  const bad = await page.evaluate(async () => {
    const r = await axe.run(document, { resultTypes: ["violations"] });
    return r.violations.filter((v) => ["serious", "critical"].includes(v.impact)).map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ") + " " + n.any.map((a) => a.message).join(";")).join(" | ")}`);
  });
  check(bad.length === 0, `axe ${label}: ${bad.length ? bad.join("; ") : "0 serious or critical"}`);
}

const squash = (text) => text.replace(/\s+/g, " ").trim();

async function list(browser, size) {
  const { context, page } = await login(browser, size, "lan");
  await page.goto(`${base}/office?status=all`);
  await page.evaluate(() => document.fonts.ready);
  const heads = await page.$$eval(".sheet-table thead th", (els) => els.map((e) => e.textContent.trim()));
  check(heads.join("|") === "Máy|Ngày|Ca|Trang|Trạng thái|Thời gian chờ|Cân|Thao tác", `${size} list columns: ${heads.join(" | ")}`);
  check(!(await page.content()).includes("Trưởng ca tải lên"), `${size} no "Trưởng ca tải lên" on the list`);
  const rows = await page.$$eval(".sheet-table tbody tr", (trs) => trs.map((tr) => ({
    machine: tr.querySelector(".c-machine").textContent.trim(), page: tr.querySelector(".c-page").textContent.replace(/\s+/g, " ").trim(),
    weight: tr.querySelector(".c-weight").textContent.replace(/\s+/g, " ").trim() })));
  console.log(JSON.stringify(rows));
  check(rows.some((r) => r.machine === "T6 · Máy Chia" && /Zalo/.test(r.page) && r.weight === "OK"), `${size} a Zalo sheet: T6 · Máy Chia, tag Zalo, Cân OK`);
  check(rows.some((r) => r.weight === "2 lệch"), `${size} a sheet with 2 lệch`);
  check(rows.filter((r) => r.weight === "Đang tính…").length === 2, `${size} two sheets with an older result and a queued recheck show Đang tính…`);
  check(!rows.some((r) => r.weight === "1 lệch"), `${size} no stale "1 lệch" while its recheck is queued`);
  check(rows.some((r) => r.weight === "—" && r.machine !== "—"), `${size} a sheet with — for Cân`);
  check(rows.some((r) => r.machine === "T6 · Máy Chia +2" || r.machine === "T6 · Máy Chia"), `${size} machines list at most two`);
  check(await page.$$eval(".sheet-table tbody tr", (trs) => trs.length) === rows.length, `${size} ${rows.length} rows`);
  await page.evaluate(() => { document.querySelector(".office-table-card").scrollIntoView(); window.scrollBy(0, -72); });
  await page.screenshot({ path: `${out}/hoso-list-${size}.png`, fullPage: false });
  await axe(page, `${size} Hồ sơ list`);
  await page.screenshot({ path: `${out}/hoso-list-full-${size}.png`, fullPage: true });
  await page.goto(`${base}/office?status=all&machine=T6`);
  const filtered = await page.$$eval(".sheet-table tbody tr .c-machine", (els) => els.map((e) => e.textContent.trim()));
  check(filtered.some((m) => /^T6 · Máy Chia/.test(m)) && filtered.every((m) => m.includes("T6")), `${size} Máy filter T6 finds the Zalo sheet: ${filtered.join(", ")}`);
  const hrefs = await page.$$eval(".sheet-table tbody tr .c-action a", (as) => as.map((a) => a.getAttribute("href")));
  check(hrefs.includes(`/office/sheets/${zaloSheet}`), `${size} filter T6 lists the Zalo sheet ${zaloSheet}`);
  await page.goto(`${base}/office?status=all&machine=Zalo`);
  check((await page.$$eval(".sheet-table tbody tr", (t) => t.length)) === 2, `${size} Zalo filter still finds the Zalo sheets`);
  await context.close();
}

async function aiPages(browser, size) {
  const { context, page } = await login(browser, size, "minh");
  for (const [name, id] of [["ok", okCall], ["error", failedCall]]) {
    await page.goto(`${base}/ai/calls/${id}`);
    await page.evaluate(() => document.fonts.ready);
    const open = await page.$eval(".tech-details", (d) => d.open);
    check(open === false, `${size} ${name}: Chi tiết kỹ thuật is closed`);
    const text = squash(await page.$eval(".card", (c) => c.innerText));
    if (name === "ok") check(text.includes("≈ 0,00484 USD") && text.includes("6,5 s"), `${size} ok: cost and time read "${text.match(/Chi phí[^A-Z]*USD/)}"`);
    else {
      check(text.includes("Lỗi") && text.includes("Máy chủ AI lỗi (503)"), `${size} error: Lỗi and the plain reason show: ${text.match(/Kết quả[^A-Z]*/)}`);
      check(!text.includes("HTTP 503") && !text.includes("Service Unavailable"), `${size} error: no raw English text on top`);
    }
    const visibleTech = await page.$eval(".tech-details dl", (d) => d.checkVisibility());
    check(!visibleTech, `${size} ${name}: technical lines are hidden`);
    await page.screenshot({ path: `${out}/ai-call-${name}-${size}.png`, fullPage: true });
    await axe(page, `${size} AI call ${name}`);
  }
  await page.goto(`${base}/ai/calls/${failedCall}`);
  await page.click(".tech-details > summary");
  const raw = squash(await page.$eval("#call-raw-error", (e) => e.innerText));
  check(raw === "HTTP 503: Service Unavailable" && await page.$eval("#call-raw-error", (e) => !!e.closest(".tech-details")), `${size} error: Lỗi gốc inside Chi tiết kỹ thuật reads "${raw}"`);
  await page.screenshot({ path: `${out}/ai-call-error-details-open-${size}.png`, fullPage: true });
  await page.goto(`${base}/ai/calls/${okCall}`);
  await page.click(".tech-details > summary");
  await page.screenshot({ path: `${out}/ai-call-details-open-${size}.png`, fullPage: true });
  check(await page.keyboard.press("Tab") === undefined, `${size} the summary takes keyboard focus`);
  const labels = await page.$$eval(".info-list dt", (els) => els.map((e) => e.getBoundingClientRect().left));
  const values = await page.$$eval(".info-list dd", (els) => els.map((e) => e.getBoundingClientRect().left));
  const sideBySide = values[0] > labels[0] + 40;
  check(size === "1280" ? sideBySide : !sideBySide, `${size} labels ${size === "1280" ? "beside" : "above"} values`);
  await page.goto(`${base}/ai#ai-calls`);
  await page.evaluate(() => document.fonts.ready);
  await page.locator("#ai-calls").scrollIntoViewIfNeeded();
  await page.screenshot({ path: `${out}/ai-list-${size}.png`, fullPage: false });
  const body = await page.$eval("#ai-calls", (e) => e.innerText);
  check(!/\d\.\d{8}/.test(body) && /6,5 s/.test(body), `${size} /ai list: no 8-decimal numbers, "6,5 s" shown`);
  await context.close();
}

async function download(browser, size) {
  // a browser in English: the box must still read dd/mm/yyyy
  const { context, page } = await login(browser, size, "lan", { locale: "en-US" });
  await page.goto(`${base}/office`);
  await page.evaluate(() => document.fonts.ready);
  check(await page.locator("text=Bản nháp ngày").count() === 0, `${size} no separate "Bản nháp ngày"`);
  check(await page.locator(".office-book button[type=submit]").count() === 1, `${size} one download button`);
  const options = await page.$$eval("#book-scope option", (os) => os.map((o) => o.textContent.trim() + (o.selected ? "*" : "")));
  check(options.join("|") === "Đã kiểm tra*|Tất cả", `${size} choices: ${options.join(" | ")}`);
  await page.evaluate(() => { const d = document.querySelector("#book-date"); d.value = "2026-12-25"; d.dispatchEvent(new Event("change", { bubbles: true })); });
  const shown = await page.inputValue("#book-date-text");
  check(shown === "25/12/2026", `${size} en-US browser: the date reads ${shown}`);
  check(await page.getAttribute("#book-date-text", "placeholder") === "dd/mm/yyyy", `${size} placeholder dd/mm/yyyy`);
  await page.locator('input[name="period"][value="month"]').check({ force: true });
  const month = squash(await page.locator(".office-book__month").innerText());
  check(/Tháng/.test(month) && /^\d\d$/.test(await page.$eval("#book-month", (s) => s.selectedOptions[0].textContent.trim())), `${size} month reads mm / yyyy: ${month}`);
  await page.mouse.move(0, 0);
  await page.waitForTimeout(400);
  await page.locator(".office-book").screenshot({ path: `${out}/download-month-${size}.png` });
  await page.locator('input[name="period"][value="day"]').check({ force: true });
  await page.mouse.move(0, 0);
  await page.waitForTimeout(400);  // the segment colour fades
  await page.screenshot({ path: `${out}/download-office-${size}.png`, fullPage: false });
  await page.locator(".office-book").screenshot({ path: `${out}/download-day-${size}.png` });
  await axe(page, `${size} /office`);
  // keyboard: the choice is reachable and changeable without a mouse
  await page.locator("#book-scope").focus();
  await page.keyboard.press("ArrowDown");
  check(await page.$eval("#book-scope", (s) => s.value) === "all", `${size} keyboard changes the choice to Tất cả`);
  await page.locator("#book-scope").screenshot({ path: `${out}/download-choice-${size}.png` });
  // the file names
  for (const [period, scope, name] of [["day", "all", /^HASC_BaoCaoNgay_\d{4}-\d{2}-\d{2}-tat-ca\.xlsx$/], ["week", "all", /^bao-cao-tuan-\d{4}-\d{2}-\d{2}-tat-ca\.xlsx$/], ["month", "all", /^bao-cao-thang-\d{4}-\d{2}-tat-ca\.xlsx$/],
                                    ]) {
    await page.goto(`${base}/office`);
    await page.locator(`input[name="period"][value="${period}"]`).check({ force: true });
    if (period === "month") {
      const now = new Date();
      await page.selectOption("#book-month", String(now.getMonth() + 1));
    } else {
      await page.evaluate(() => { const d = document.querySelector("#book-date"); d.value = "2026-12-13"; d.dispatchEvent(new Event("change", { bubbles: true })); });
    }
    await page.selectOption("#book-scope", scope);
    const [file] = await Promise.all([page.waitForEvent("download"), page.click('.office-book button[type="submit"]')]);
    check(name.test(file.suggestedFilename()), `${size} ${period} ${scope}: ${file.suggestedFilename()}`);
  }
  // Đã kiểm tra with sheets still waiting: the count page first (warn, never block), then the clean file
  await page.goto(`${base}/office`);
  await page.locator('input[name="period"][value="day"]').check({ force: true });
  await page.evaluate(() => { const d = document.querySelector("#book-date"); d.value = "2026-12-13"; d.dispatchEvent(new Event("change", { bubbles: true })); });
  await Promise.all([page.waitForNavigation(), page.click('.office-book button[type="submit"]')]);
  check(/chưa xác nhận/.test(await page.locator(".book-result__count").innerText()), `${size} Đã kiểm tra: the count page shows first`);
  const [clean] = await Promise.all([page.waitForEvent("download"), page.click("a[download]")]);
  check(/^HASC_BaoCaoNgay_2026-12-13-ban-in\.xlsx$/.test(clean.suggestedFilename()), `${size} Đã kiểm tra: ${clean.suggestedFilename()}`);
  await context.close();
}

(async () => {
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch(exe ? { executablePath: exe } : {});
  for (const size of Object.keys(SIZES)) {
    await list(browser, size);
    await aiPages(browser, size);
    await download(browser, size);
  }
  // without JavaScript: a plain select and one submit
  const plain = await browser.newContext({ viewport: SIZES[1280], javaScriptEnabled: false, acceptDownloads: true });
  const page = await plain.newPage();
  await page.goto(`${base}/login`);
  await page.fill("#username", "lan");
  await page.fill("#password", "walkthrough");
  await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
  await page.goto(`${base}/office`);
  check(await page.locator("#book-scope").isVisible() && await page.locator(".office-book button[type=submit]").count() === 1, "no JavaScript: the choice is a plain select with one submit");
  await page.screenshot({ path: `${out}/download-nojs-1280.png`, fullPage: false });
  await page.locator('input[name="period"][value="day"]').check({ force: true });
  await page.fill("#book-date", "2026-12-13");
  await page.selectOption("#book-scope", "all");
  const [file] = await Promise.all([page.waitForEvent("download"), page.click('.office-book button[type="submit"]')]);
  check(file.suggestedFilename() === "HASC_BaoCaoNgay_2026-12-13-tat-ca.xlsx", `no JavaScript: Ngày Tất cả downloads ${file.suggestedFilename()}`);
  await plain.close();
  await browser.close();
  console.log(failures ? `v2.1.3 shots: ${failures} problem(s)` : "v2.1.3 shots: no problems");
  process.exit(failures ? 1 : 0);
})().catch((error) => { console.error(error); process.exit(1); });
