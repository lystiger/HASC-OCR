// Screenshots, axe and behaviour checks of the basic tour, from a running demo site built by scripts/ui_seed.py
// (account `moi` is the office user who has not seen the tour; every other seeded account has).
//   node scripts/tour_shots.js <base url> <out folder> [chromium path]
// Needs `playwright` and `axe-core` for Node on NODE_PATH. Demo data only. Run it on a fresh seed: the first walk at
// 1440 px is the automatic one (it ends the tour for `moi`); the walk at 375 px replays it from Trợ giúp.
const { chromium } = require("playwright");
const fs = require("fs");
const [base, out, exe] = process.argv.slice(2);
const SIZES = [{ width: 1440, height: 900 }, { width: 375, height: 812 }];
const WORDS = [
  ["Hồ sơ", "Biểu mẫu đã gửi về."], ["Mở biểu mẫu", "Xem ảnh và số AI đọc."], ["Cần kiểm tra", "Việc cần làm trước. Ngày / ca đã đúng thì bấm Đã đúng."],
  ["Tải ảnh lên", "Khi không gửi qua Zalo."], ["Kế hoạch", "Tải tệp KHSX mới nhất."], ["Biểu mẫu in", "Chọn mẫu, bấm In."],
  ["Trợ giúp", "Xem lại hướng dẫn ở đây."],
];
let problems = 0;
const fail = (message) => { problems++; console.log(`FAIL ${message}`); };
const ok = (message) => console.log(`ok   ${message}`);

async function login(page, user) {
  await page.goto(`${base}/login`);
  await page.fill("#username", user); await page.fill("#password", "walkthrough");
  await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
}

const card = (page) => page.locator(".tour__card");

async function axeOnStep(page, label) {
  await page.addScriptTag({ path: require.resolve("axe-core") });
  const result = await page.evaluate(async () => {
    const r = await axe.run(document, { resultTypes: ["violations"] });
    return r.violations.filter((v) => v.impact === "serious" || v.impact === "critical")
      .map((v) => `${v.id} (${v.impact}): ${v.nodes.slice(0, 2).map((n) => n.target.join(" ")).join(" | ")}`);
  });
  if (result.length) result.forEach((line) => fail(`axe ${label}: ${line}`)); else ok(`axe ${label}: 0 serious or critical`);
}

// Walks every step the tour shows; returns the titles in order.
async function walk(page, size, prefix) {
  const titles = [];
  for (let guard = 0; guard < 10; guard++) {
    await card(page).waitFor({ timeout: 5000 });
    await page.waitForTimeout(250);
    const title = (await page.textContent(".tour__title")).trim();
    const count = (await page.textContent(".tour__count")).trim();
    const n = Number(count.split("/")[0]);
    titles.push(title);
    const line = (await page.textContent(".tour__line")).trim();
    const words = WORDS[n - 1];
    if (!words || words[0] !== title || words[1] !== line) fail(`${prefix} step ${n}: words "${title}" · "${line}"`);
    const box = await card(page).boundingBox();
    if (box.x < 0 || box.y < 0 || box.x + box.width > size.width + 0.5 || box.y + box.height > size.height + 0.5) fail(`${prefix} step ${n}: card leaves the window ${JSON.stringify(box)}`);
    const inCard = await page.evaluate(() => document.querySelector(".tour__card").contains(document.activeElement));
    if (!inCard) fail(`${prefix} step ${n}: focus is not in the card`);
    await page.screenshot({ path: `${out}/${size.width}-step${n}.png` });
    await axeOnStep(page, `${size.width} px step ${n} (${title})`);
    const last = n === WORDS.length;
    const nextLabel = (await page.textContent(".tour__next")).trim();
    if (nextLabel !== (last ? "Xong" : "Tiếp")) fail(`${prefix} step ${n}: primary button says "${nextLabel}"`);
    await page.click(".tour__next");
    if (last) break;
  }
  await page.locator(".tour").waitFor({ state: "detached", timeout: 5000 });
  return titles;
}

(async () => {
  fs.mkdirSync(out, { recursive: true });
  const browser = await chromium.launch(exe ? { executablePath: exe } : {});

  // 1440 px: it starts by itself on the first office page; Xong ends it; it does not start again.
  {
    const size = SIZES[0];
    const context = await browser.newContext({ viewport: size, deviceScaleFactor: 1, locale: "vi-VN" });
    const page = await context.newPage();
    await login(page, "moi");
    const seen = page.waitForResponse((r) => r.url().endsWith("/office/tour/seen") && r.request().method() === "POST");
    const titles = await walk(page, size, "1440");
    const response = await seen;
    if (response.status() !== 204) fail(`Xong posted ${response.status()}`); else ok("Xong set tour_seen_at (POST 204)");
    titles.length === 7 ? ok("1440: all 7 steps shown") : fail(`1440 showed ${titles.length} steps: ${titles}`);
    await page.reload(); await page.waitForTimeout(600);
    (await card(page).count()) === 0 ? ok("1440: reload does not start it again") : fail("1440: the tour started again after Xong");
    await page.goto(`${base}/office/forms`); await page.waitForTimeout(600);
    (await card(page).count()) === 0 ? ok("1440: another page does not start it again") : fail("1440: the tour started on another page");
    await context.close();
    const login2 = await browser.newContext({ viewport: size, locale: "vi-VN" });
    const page2 = await login2.newPage();
    await login(page2, "moi"); await page2.waitForTimeout(600);
    (await card(page2).count()) === 0 ? ok("1440: a new login does not start it") : fail("1440: the tour started at a new login");

    // Replay from Trợ giúp: one item, Xem hướng dẫn.
    await page2.click("#tour-help");
    const items = await page2.locator(".topbar-help [role=menuitem]").allTextContents();
    items.length === 1 && items[0].trim() === "Xem hướng dẫn" ? ok("help menu has one item: Xem hướng dẫn") : fail(`help menu items: ${items}`);
    await page2.screenshot({ path: `${out}/${size.width}-help-menu.png` });
    await page2.click("[data-tour-start]");
    await card(page2).waitFor({ timeout: 5000 });
    (await page2.textContent(".tour__title")).trim() === "Hồ sơ" ? ok("replay starts at step 1") : fail("replay did not start at step 1");

    // The page under the scrim does not react to clicks; Esc ends the tour; focus stays in the card until then.
    const before = page2.url();
    await page2.mouse.click(110, 235); // the Biểu mẫu in link of the sidebar, under the scrim
    await page2.mouse.click(1100, 300); // a Lọc / tile area
    await page2.waitForTimeout(300);
    page2.url() === before && (await card(page2).count()) === 1 ? ok("clicks under the scrim do nothing") : fail("a click went through the scrim");
    await page2.keyboard.press("Tab"); await page2.keyboard.press("Tab"); await page2.keyboard.press("Tab"); await page2.keyboard.press("Tab");
    const stillIn = await page2.evaluate(() => document.querySelector(".tour__card").contains(document.activeElement));
    stillIn ? ok("Tab cycles inside the card") : fail("Tab left the card");
    const esc = page2.waitForResponse((r) => r.url().endsWith("/office/tour/seen"));
    await page2.keyboard.press("Escape");
    await esc;
    (await card(page2).count()) === 0 ? ok("Esc ends the tour and posts seen") : fail("Esc did not end the tour");

    // An empty Hồ sơ skips step 2.
    await page2.goto(`${base}/office?date=2000-01-01`); await page2.waitForTimeout(400);
    await page2.click("#tour-help"); await page2.click("[data-tour-start]");
    const seenTitles = [];
    for (let i = 0; i < 3; i++) { await card(page2).waitFor(); seenTitles.push((await page2.textContent(".tour__title")).trim());
      if (i === 1) await page2.screenshot({ path: `${out}/${size.width}-empty-hoso-skip.png` }); // step 2 is skipped: Cần kiểm tra follows Hồ sơ
      await page2.click(".tour__next"); await page2.waitForTimeout(150); }
    seenTitles.join("|") === "Hồ sơ|Cần kiểm tra|Tải ảnh lên" ? ok("empty Hồ sơ skips step 2") : fail(`empty Hồ sơ gave ${seenTitles}`);
    await login2.close();
  }

  // 375 px: the sidebar is folded away, so step 1 is skipped; the tour still reaches Trợ giúp.
  {
    const size = SIZES[1];
    const context = await browser.newContext({ viewport: size, deviceScaleFactor: 1, hasTouch: true, locale: "vi-VN" });
    const page = await context.newPage();
    await login(page, "moi"); await page.waitForTimeout(500);
    if (await card(page).count()) fail("375: the tour started although the account has seen it");
    await page.click("#tour-help");
    await page.screenshot({ path: `${out}/${size.width}-help-menu.png` });
    await page.click("[data-tour-start]");
    const titles = await walk(page, size, "375");
    titles.join("|") === "Mở biểu mẫu|Cần kiểm tra|Tải ảnh lên|Kế hoạch|Biểu mẫu in|Trợ giúp" ? ok("375: step 1 skipped, the tour reaches Trợ giúp") : fail(`375 showed ${titles}`);
    await context.close();
  }

  await browser.close();
  console.log(problems ? `${problems} problems` : "tour: no problems");
  process.exit(problems ? 1 : 0);
})().catch((error) => { console.error(error); process.exit(1); });
