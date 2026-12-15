// Behaviour checks for the tour that need a real browser, from a running demo site built by scripts/ui_seed.py
// (account `moi` has not seen the tour, `lan` has). Run on a fresh seed: the run ends the tour for `moi`.
//   node scripts/tour_regress.js <base url> [chromium path]
// TEST v2.1.1 findings: F02 a saved position never resumes in another login, F03 a click on the scrim keeps focus in
// the card, F04 a resize re-checks the step, F07 after a resize the target and the card's buttons are in the window,
// and on a phone the card never covers its own target.
// Each section runs in its own browser context and reports on its own. Needs `playwright` for Node on NODE_PATH. Demo data only.
const { chromium } = require("playwright");
const [base, exe] = process.argv.slice(2);
const BIG = { width: 1440, height: 900 };
const PHONE = { width: 375, height: 812 };
let problems = 0;
const fail = (message) => { problems++; console.log(`FAIL ${message}`); };
const ok = (message) => console.log(`ok   ${message}`);
const check = (condition, good, bad) => (condition ? ok(good) : fail(bad));

async function login(page, user) {
  await page.goto(`${base}/login`);
  await page.fill("#username", user); await page.fill("#password", "walkthrough");
  await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
}
const count = async (page) => ((await page.locator(".tour__count").count()) ? (await page.textContent(".tour__count")).trim() : "none");
async function tourAt(page, wanted) {
  try { await page.waitForFunction((w) => { const c = document.querySelector(".tour__count"); return c && c.textContent.trim() === w; }, wanted, { timeout: 4000 }); } catch (e) { /* reported by the caller */ }
  return count(page);
}
async function advance(page) {
  const before = await count(page);
  await page.click(".tour__next");
  await page.waitForFunction((b) => { const c = document.querySelector(".tour__count"); return c && c.textContent.trim() !== b; }, before, { timeout: 5000 });
}
async function goTo(page, wanted) {
  await page.locator(".tour__card").waitFor({ timeout: 5000 });
  for (let guard = 0; guard < 7 && (await tourAt(page, wanted)) !== wanted; guard++) await advance(page);
  return count(page);
}
const inCard = (page) => page.evaluate(() => { const card = document.querySelector(".tour__card"); return !!card && card.contains(document.activeElement); });
const focusOn = (page) => page.evaluate(() => document.activeElement.tagName);
const overlap = (a, b) => a.x < b.x + b.width && b.x < a.x + a.width && a.y < b.y + b.height && b.y < a.y + a.height;

// An account that has seen the tour, a fresh context, the tour replayed from Trợ giúp on /office.
async function replayContext(browser, size) {
  const context = await browser.newContext({ viewport: size, locale: "vi-VN", hasTouch: size.width < 640 });
  const page = await context.newPage();
  await login(page, "lan");
  await page.goto(`${base}/office`); await page.waitForTimeout(300);
  await page.click("#tour-help"); await page.click("[data-tour-start]");
  await page.locator(".tour__card").waitFor({ timeout: 5000 });
  return { context, page };
}

// F02: a tour position saved in one login is never resumed by another.
async function f02SameTab(browser) {
  const context = await browser.newContext({ viewport: BIG, locale: "vi-VN" });
  const page = await context.newPage();
  await login(page, "moi");
  check((await goTo(page, "5/8")) === "5/8", "F02 same tab, setup: the first login reaches 5/8", `F02 same tab, setup: 5/8 not reached (${await count(page)})`);
  await page.goto(`${base}/logout`);
  const left = await page.evaluate(() => sessionStorage.length);
  check(left === 0, "F02: the logout page clears what the tour saved", `F02: ${left} sessionStorage item(s) survive the logout page`);
  await login(page, "moi");
  check((await tourAt(page, "1/8")) === "1/8", "F02: a new login in the same tab starts at 1/8", `F02: a new login showed ${await count(page)}, the position of the login before`);
  await context.close();
}

async function f02OtherSessionSkipped(browser) {
  const context = await browser.newContext({ viewport: BIG, locale: "vi-VN" });
  const stale = await context.newPage();
  await login(stale, "moi");
  check((await goTo(stale, "5/8")) === "5/8", "F02 probe, setup: the left-over tab is at 5/8", `F02 probe, setup: 5/8 not reached (${await count(stale)})`);

  const other = await browser.newContext({ viewport: BIG, locale: "vi-VN" });
  const second = await other.newPage();
  await login(second, "moi");
  await second.locator(".tour__card").waitFor({ timeout: 5000 });
  const seen = second.waitForResponse((r) => r.url().endsWith("/office/tour/seen"));
  await second.click(".tour__skip");
  check((await seen).status() === 204, "F02 probe, setup: Bỏ qua in the other session posted seen (204)", "F02 probe, setup: Bỏ qua did not post seen");
  await other.close();

  const fresh = await context.newPage();
  await fresh.goto(`${base}/logout`); await login(fresh, "moi"); await fresh.waitForTimeout(500);
  check((await count(fresh)) === "none", "F02 probe, setup: the new login shows no tour", `F02 probe, setup: the new login showed ${await count(fresh)}`);
  await stale.goto(`${base}/operator`); await stale.waitForTimeout(800);
  check((await count(stale)) === "none", "F02: the left-over tab does not resume after Bỏ qua elsewhere and a new login", `F02: the left-over tab resumed at ${await count(stale)}`);
  await context.close();
}

async function f02ReplayStillCrossesPages(browser) {
  const { context, page } = await replayContext(browser, BIG);
  check((await goTo(page, "5/8")) === "5/8" && page.url().endsWith("/operator"), "F02: a replay crosses to /operator within one login", `F02: the replay reached ${await count(page)} at ${page.url()}`);
  await page.reload();
  check((await tourAt(page, "5/8")) === "5/8", "F02: a reload inside the login resumes 5/8", `F02: the reload gave ${await count(page)}`);
  await context.close();
}

// F03 and F04 on a desktop window that then shrinks to a phone.
async function f03f04(browser) {
  const { context, page } = await replayContext(browser, BIG);
  await page.mouse.click(3, BIG.height - 3);
  check((await inCard(page)) && (await page.locator(".tour__card").count()) === 1, "F03 1440: a scrim click keeps focus in the card and the dialog open", `F03 1440: after a scrim click focus is on ${await focusOn(page)}`);

  check((await page.textContent(".tour__title")).trim() === "Hồ sơ", "F04 setup: step 1 shown at 1440 px", "F04 setup: not on step 1");
  await page.setViewportSize({ width: 1200, height: 800 });
  await page.waitForTimeout(300);
  const spot = await page.locator(".tour__spot").boundingBox();
  const link = await page.locator('.office-nav a[href="/office"]').boundingBox();
  check(spot && link && Math.abs(spot.x - (link.x - 4)) < 1.5 && Math.abs(spot.y - (link.y - 4)) < 1.5, "F04: a resize that keeps the target moves the cut-out with it", `F04: cut-out ${JSON.stringify(spot)} against link ${JSON.stringify(link)}`);
  await page.setViewportSize(PHONE);
  await page.waitForTimeout(600);
  check((await count(page)) === "2/8", "F04: shrinking to 375 px skips the hidden sidebar link, step 2 shows", `F04: after shrinking the tour shows ${await count(page)}`);
  check(await page.evaluate(() => { const r = document.querySelector(".tour__spot").getBoundingClientRect(); return r.right > 0 && r.left < innerWidth; }), "F04: the cut-out is on screen", "F04: the cut-out is off screen");
  check(await inCard(page), "F04: focus is in the card after the skip", `F04: focus is on ${await focusOn(page)} after the skip`);
  await context.close();
}

// F03 at 375 px, and the card against its target on step 6.
async function phone(browser) {
  const { context, page } = await replayContext(browser, PHONE);
  await page.mouse.click(3, 3);
  check((await inCard(page)) && (await page.locator(".tour__card").count()) === 1, "F03 375: a scrim click keeps focus in the card and the dialog open", `F03 375: after a scrim click focus is on ${await focusOn(page)}`);
  await page.mouse.click(3, PHONE.height - 3);
  check(await inCard(page), "F03 375: a click at the bottom edge keeps focus in the card", `F03 375: focus is on ${await focusOn(page)}`);

  check((await goTo(page, "7/8")) === "7/8", "375 setup: step 7 (Biểu mẫu in) reached", `375 setup: step 7 not reached (${await count(page)})`);
  await page.waitForTimeout(500);
  const card = await page.locator(".tour__card").boundingBox();
  const target = await page.locator(".form-card").first().boundingBox();
  const action = await page.locator(".form-card .form-card__action").first().boundingBox();
  check(card && target && !overlap(card, target), "375 step 6: the card does not cover the first form card", `375 step 6: card ${JSON.stringify(card)} covers target ${JSON.stringify(target)}`);
  check(card && action && !overlap(card, action), "375 step 6: Mở để in stays uncovered", "375 step 6: the card covers Mở để in");
  check(card && card.y >= 0 && card.y + card.height <= PHONE.height + 0.5, "375 step 6: the card is inside the window", `375 step 6: card ${JSON.stringify(card)} leaves the window`);
  await context.close();
}

// F07: a live resize 1440x900 -> 375x812 at every step the tour shows: the target and the card with its primary button
// end inside the window, in normal and reduced motion. A step that the narrow window hides (the sidebar link) moves on.
async function f07(browser) {
  for (const reducedMotion of ["no-preference", "reduce"]) {
    const seenSteps = [];
    for (let want = 1; want <= 8; want++) {
      const context = await browser.newContext({ viewport: BIG, locale: "vi-VN", reducedMotion });
      const page = await context.newPage();
      await login(page, "lan");
      await page.goto(`${base}/office`); await page.waitForTimeout(300);
      await page.click("#tour-help"); await page.click("[data-tour-start]");
      await page.locator(".tour__card").waitFor({ timeout: 5000 });
      if ((await goTo(page, `${want}/8`)) !== `${want}/8`) { fail(`F07 ${reducedMotion} step ${want}: setup, the tour shows ${await count(page)}`); await context.close(); continue; }
      await page.waitForTimeout(500);
      await page.setViewportSize(PHONE);
      await page.waitForTimeout(1000);
      const shown = await count(page);
      const at = await page.evaluate(() => {
        const step = JSON.parse(document.getElementById("tour-config").getAttribute("data-steps"))[Number(document.querySelector(".tour__count").textContent.split("/")[0]) - 1];
        const rect = (el) => { const r = el.getBoundingClientRect(); return { top: r.top, bottom: r.bottom, left: r.left, right: r.right }; };
        return { target: rect(document.querySelector(step.target)), card: rect(document.querySelector(".tour__card")), next: rect(document.querySelector(".tour__next")), back: document.querySelector(".tour__back").hidden ? null : rect(document.querySelector(".tour__back")), skip: rect(document.querySelector(".tour__skip")) };
      });
      const inside = (r) => r.top >= -0.5 && r.bottom <= PHONE.height + 0.5 && r.left >= -0.5 && r.right <= PHONE.width + 0.5;
      const label = `F07 ${reducedMotion} ${want}/8 -> ${shown}`;
      const bad = ["target", "card", "next", "skip"].filter((k) => !inside(at[k])).concat(at.back && !inside(at.back) ? ["back"] : []);
      check(!bad.length, `${label}: target, card and buttons are in the 375x812 window`, `${label}: outside the window: ${bad.map((k) => `${k} ${at[k].top.toFixed(0)}-${at[k].bottom.toFixed(0)}`).join(", ")}`);
      seenSteps.push(shown);
      await context.close();
    }
  }
}

(async () => {
  const browser = await chromium.launch(exe ? { executablePath: exe } : {});
  const sections = [f02SameTab, f02OtherSessionSkipped, f02ReplayStillCrossesPages, f03f04, phone, f07];
  for (const run of sections) {
    try { await run(browser); } catch (error) { fail(`${run.name}: ${String(error.message || error).split("\n")[0]}`); }
  }
  await browser.close();
  console.log(problems ? `tour regress: ${problems} problem(s)` : "tour regress: no problems");
  process.exit(problems ? 1 : 0);
})().catch((error) => { console.error(error); process.exit(1); });
