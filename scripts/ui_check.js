// Measures every page in Chromium at 375 and 1440 px against the UI rules. Needs `playwright` on NODE_PATH and the
// site running on seeded data (scripts/ui_seed.py).  node scripts/ui_check.js <base url> [chromium path]
const { chromium } = require("playwright");
const [base, exe] = process.argv.slice(2);
const SIZES = { 375: { width: 375, height: 812 }, 1440: { width: 1440, height: 900 } };
const EXTRA_SIZES = {
  1280: { width: 1280, height: 720, user: "minh", paths: ["/office", "/office/plans/4#line-41"] },
  1920: { width: 1920, height: 1080, user: "minh", paths: ["/office", "/office/plans/4#line-41"] },
};
const MONTH = new Date().toISOString().slice(0, 7);  // the month of the demo data (scripts/ui_seed.py dates are relative to today)
const PAGES = {
  minh: ["/office", `/office/book?period=month&month=${MONTH}`, "/office/book?period=month&month=2020-01",
         "/office?status=unconfirmed&from=2000-01-01&to=2999-12-31", "/office/sheets/1", "/office/sheets/2", "/office/sheets/3", "/office/sheets/6", "/office/upload",
         "/office/forms", "/office/plans", "/office/plans/1", "/office/plans/3", "/office/plans/4#line-41", "/ai", "/admin/accounts",
         "/admin/accounts/history", "/account", "/change-password"],
  an: ["/operator"],
  lan: ["/office/forms"],
  moi: ["/office"], // has not seen the tour: it starts by itself, and the page is measured with its card open
  "": ["/login", "/forgot-password"],
};
const PRINT_PAGES = {
  "bao-cao-may-thoi": { sheets: 2, w: 297, h: 210 }, "bao-cao-san-xuat-ngay": { sheets: 1, w: 210, h: 297 },
  "thong-tin-hat-dau-vao": { sheets: 1, w: 210, h: 297 }, "bao-cao-may-thoi-cu": { sheets: 2, w: 297, h: 210 },
  "gui-anh-zalo": { sheets: 1, w: 210, h: 297 },
};
// Cards the library shows each role, by heading: employee 4 + 1, admin 5 (the 4 and the QR poster card) + 1.
const LIBRARY = { lan: [["Đang dùng", 4], ["Mẫu cũ", 1]], minh: [["Đang dùng", 5], ["Mẫu cũ", 1]] };

// Runs inside the page. Returns the rule breaks found there and how many badges the page has.
function measure(width) {
  const out = [];
  const px = (v) => parseFloat(v) || 0;
  const rgba = (c) => { const m = c.match(/[\d.]+/g).map(Number); return { r: m[0], g: m[1], b: m[2], a: m.length > 3 ? m[3] : 1 }; };
  const lin = (v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); };
  const lum = (c) => 0.2126 * lin(c.r) + 0.7152 * lin(c.g) + 0.0722 * lin(c.b);
  const ratio = (a, b) => { const [hi, lo] = [lum(a), lum(b)].sort((x, y) => y - x); return (hi + 0.05) / (lo + 0.05); };
  const visible = (el) => { const r = el.getBoundingClientRect(); const s = getComputedStyle(el); return r.width > 0 && r.height > 0 && s.visibility !== "hidden" && s.display !== "none"; };
  const doc = document.documentElement;

  if (doc.scrollWidth > width) out.push(`page is ${doc.scrollWidth}px wide in a ${width}px window`);

  // Users read Vietnamese: no internal status keys or English state words in the text, hidden panels included.
  // The capital "OK" is the one word the office uses for a good weight check and a good AI call (v2.1.3), so only lowercase ok is flagged.
  const body = document.body.cloneNode(true);
  body.querySelectorAll("script, style, code, pre, .formula, details.formula-details").forEach((e) => e.remove());
  const words = (body.textContent + " " + [...document.querySelectorAll("[title], [placeholder], [aria-label]")]
    .map((e) => [e.title, e.getAttribute("placeholder"), e.getAttribute("aria-label")].join(" ")).join(" "));
  const raw = words.match(/(?<![\p{L}_])(ok|done|pending|failed|error|true|false|null|None|undefined|NaN|needs_review|in_review)(?![\p{L}_])/gu);
  if (raw) out.push(`internal or English words shown: ${[...new Set(raw)].join(", ")}`);

  const sidebar = document.querySelector(".office-sidebar");
  const bar = document.querySelector(".app-topbar, .site-header");
  const barBottom = bar ? bar.getBoundingClientRect().bottom : 0;
  if (sidebar && width >= 901) {
    const r = sidebar.getBoundingClientRect();
    if (Math.abs(r.top - barBottom) > 1 || Math.abs(r.bottom - window.innerHeight) > 1) out.push(`sidebar spans ${Math.round(r.top)}-${Math.round(r.bottom)}px, window is ${barBottom}-${window.innerHeight}px`);
  }

  // Nothing but the bar itself may draw text over the top bar (the page starts under it, a fixed sheet may cover it).
  if (bar && !document.querySelector(".line-panel.is-open, .tour")) { // an open phone sheet or the tour scrim covers the page and the bar
    const rect = bar.getBoundingClientRect();
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    for (let node; (node = walker.nextNode());) {
      const el = node.parentElement;
      if (!node.textContent.trim() || el.closest(".app-topbar, .site-header, .toast-region, .line-panel, .tour, script, style, [hidden]")) continue;
      const range = document.createRange(); range.selectNodeContents(node);
      const r = range.getBoundingClientRect();
      if (r.width && r.height && visible(el) && r.top < rect.bottom - 1 && r.bottom > rect.top + 1) { out.push(`text "${node.textContent.trim().slice(0, 30)}" is under the top bar`); break; }
    }
  }

  // Radios and checkboxes are the site's own drawings, never the browser's.
  document.querySelectorAll('input[type="radio"], input[type="checkbox"]').forEach((el) => {
    if (el.matches(".menu-toggle")) return;
    const s = getComputedStyle(el);
    if (s.appearance !== "none" && s.display !== "none") out.push(`${el.type} ${el.name || el.id} has appearance ${s.appearance}`);
  });

  // The #line-ID of a redirect opens that line's panel, with its buttons on screen.
  const hashMatch = /^#line-(\d+)$/.exec(location.hash);
  if (hashMatch) {
    const panel = document.getElementById("line-" + hashMatch[1]);
    if (!panel || !panel.classList.contains("is-open") || !visible(panel)) out.push(`#${panel ? panel.id : "line-" + hashMatch[1]} did not open its panel`);
    else {
      const save = panel.querySelector("[data-save]");
      const sr = save && save.getBoundingClientRect();
      if (!sr || sr.bottom > window.innerHeight + 1 || sr.top < 0) out.push("the panel's Lưu xác nhận button is not on screen");
      if (save && !save.disabled) out.push("Lưu xác nhận is enabled on first open");
      if (panel.querySelector(".choice__radio:checked")) out.push("a confirmation radio is pre-selected on first open");
      const pr = panel.getBoundingClientRect();
      const closeBtn = panel.querySelector(".line-panel__close");
      if (!closeBtn || !visible(closeBtn)) out.push("panel × close button is missing");
      else {
        const cr = closeBtn.getBoundingClientRect();
        if (cr.top < pr.top - 1 || cr.bottom > pr.top + 65 || cr.right > pr.right + 1 || cr.left < pr.right - 65) {
          out.push(`panel × is outside top-right 64x64px (rel left=${Math.round(cr.left - pr.left)}, top=${Math.round(cr.top - pr.top)}, rightGap=${Math.round(pr.right - cr.right)})`);
        }
      }
      if (width <= 900 && (pr.width < width - 1 || pr.height < window.innerHeight - 1)) out.push(`the phone sheet is ${Math.round(pr.width)}x${Math.round(pr.height)}, not full screen`);
      if (!document.querySelector("tr.plan-line.is-selected")) out.push("no row is marked selected");
    }
  }

  document.querySelectorAll('input[type="file"]').forEach((el) => {
    if (!el.closest(".file-pick")) out.push(`file input "${el.name}" is outside .file-pick`);
  });

  const folded = [...document.querySelectorAll("details:not([open])")];
  folded.forEach((d) => { d.open = true; }); // a select in a row menu is measured open, as a person sees it
  const canvas = document.createElement("canvas").getContext("2d");
  document.querySelectorAll("select").forEach((el) => {
    if (!visible(el)) return;
    const s = getComputedStyle(el);
    if (s.appearance !== "none") out.push(`select #${el.id || el.name} has appearance ${s.appearance}`);
    canvas.font = `${s.fontWeight} ${s.fontSize} ${s.fontFamily}`;
    const room = el.clientWidth - px(s.paddingLeft) - px(s.paddingRight);
    [...el.options].forEach((o) => {
      const need = canvas.measureText(o.textContent.trim()).width;
      if (need > room + 0.5) out.push(`select #${el.id || el.name}: "${o.textContent.trim()}" needs ${Math.ceil(need)}px, has ${Math.floor(room)}px`);
    });
  });

  folded.forEach((d) => { d.open = false; });

  document.querySelectorAll('input[type="date"]').forEach((el) => {
    const box = el.closest(".date-field");
    const text = box && box.querySelector(".date-field__text");
    if (!text) { out.push(`date input #${el.id} was not turned into a dd/mm/yyyy box`); return; }
    const shown = text.value;
    if (shown && !/^\d{2}\/\d{2}\/\d{4}$/.test(shown)) out.push(`date #${el.id} shows "${shown}"`);
    if (el.value && !/^\d{4}-\d{2}-\d{2}$/.test(el.value)) out.push(`date #${el.id} would send "${el.value}"`);
    if (!shown && text.placeholder !== "dd/mm/yyyy") out.push(`date #${el.id} has no dd/mm/yyyy hint`);
  });

  // The period form (decision 010): three segments and one download, all 40 px tall, with the one field the choice needs.
  const book = document.querySelector(".office-book");
  if (book) {
    const form = book.querySelector("form");
    if (!form || form.method !== "get" || !form.action.endsWith("/office/book")) out.push("the period form is not a plain GET to /office/book");
    const radios = [...book.querySelectorAll('input[name="period"]')];
    if (radios.map((r) => r.value).join() !== "day,week,month") out.push(`period choices are ${radios.map((r) => r.value)}`);
    const field = [...book.querySelectorAll('select, input[type="text"]')].find(visible);
    const fieldHeight = Math.round(field.getBoundingClientRect().height);  // 40 px, more on a wide screen where rem grows
    const switcher = book.querySelector(".switcher").getBoundingClientRect();
    if (Math.round(switcher.height) !== fieldHeight) out.push(`the period choices are ${Math.round(switcher.height)}px tall, the fields ${fieldHeight}px`);
    const buttons = [...book.querySelectorAll("button[type=submit]")].filter(visible);
    if (buttons.length !== 1) out.push(`${buttons.length} download buttons in the period form`);
    else if (Math.round(buttons[0].getBoundingClientRect().height) !== fieldHeight) out.push(`download button is ${Math.round(buttons[0].getBoundingClientRect().height)}px, the fields ${fieldHeight}px`);
    const shown = (sel) => [...book.querySelectorAll(sel)].some(visible);
    for (const [value, day, month] of [["day", true, false], ["week", true, false], ["month", false, true]]) {
      const radio = radios.find((r) => r.value === value);
      radio.checked = true;
      radio.dispatchEvent(new Event("change", { bubbles: true }));
      if (shown(".office-book__day") !== day || shown(".office-book__month") !== month) out.push(`with "${value}" chosen the date field is ${shown(".office-book__day") ? "shown" : "hidden"} and the month field ${shown(".office-book__month") ? "shown" : "hidden"}`);
    }
    radios[0].checked = true;
    if (doc.scrollWidth > width) out.push("the period form makes the page wider than the window");
  }

  const heights = new Set();
  document.querySelectorAll('select, input[type="text"], input[type="password"], input[type="number"]').forEach((el) => {
    if (!visible(el) || el.closest(".plan-correct, .row-menu__panel, .review-table")) return;
    heights.add(Math.round(el.getBoundingClientRect().height));
  });
  if (heights.size > 1) out.push(`one-line fields have different heights: ${[...heights].join(", ")}`);

  document.querySelectorAll(".badge").forEach((el) => {
    if (!visible(el)) return;
    if (!el.querySelector("svg")) out.push(`badge "${el.textContent.trim()}" has no svg icon`);
    const s = getComputedStyle(el), fg = rgba(s.color), bg = rgba(s.backgroundColor);
    const size = px(s.fontSize);
    const cr = ratio(fg, bg);
    if (cr < 4.5) out.push(`badge "${el.textContent.trim()}" contrast ${cr.toFixed(2)}`);
    if (size < 12.5) out.push(`badge "${el.textContent.trim()}" is ${size}px`);
  });

  document.querySelectorAll(".status-text").forEach((el) => {
    if (!visible(el)) return;
    if (!el.querySelector("svg")) out.push(`status text "${el.textContent.trim()}" has no svg icon`);
  });

  // Warning yellow #f1c21b (rgb(241, 194, 27)) may never be used as text colour.
  document.querySelectorAll("*").forEach((el) => {
    if (!visible(el)) return;
    const hasText = [...el.childNodes].some((n) => n.nodeType === 3 && n.textContent.trim());
    if (!hasText) return;
    const c = rgba(getComputedStyle(el).color);
    if (c.r === 241 && c.g === 194 && c.b === 27) out.push(`element uses #f1c21b as text colour: "${el.textContent.trim().slice(0, 40)}"`);
  });

  document.querySelectorAll(".plan-table .plan-actions").forEach((el) => {
    if (!visible(el)) return;
    const tops = [...el.children].map((c) => Math.round(c.getBoundingClientRect().top));
    if (width >= 601 && new Set(tops).size > 1) out.push(`plan actions are on ${new Set(tops).size} lines`);
  });

  const badges = [...document.querySelectorAll(".badge")].filter(visible);
  document.querySelectorAll("td").forEach((td) => {
    const n = [...td.querySelectorAll(".badge")].filter(visible).length;
    if (n > 1) out.push(`a table cell has ${n} badges: "${td.textContent.replace(/\s+/g, " ").trim().slice(0, 60)}"`);
  });
  badges.forEach((el) => {
    const n = el.querySelector(".num");
    if (n && n.textContent.trim() === "0") out.push(`badge "${el.textContent.replace(/\s+/g, " ").trim()}" shows a zero count`);
  });
  document.querySelectorAll("#plan-list tbody tr").forEach((tr) => {
    const n = [...tr.querySelectorAll(".badge")].filter(visible).length;
    if (n > 1) out.push(`Kế hoạch row has ${n} badges: "${tr.textContent.replace(/\s+/g, " ").trim().slice(0, 50)}"`);
  });

  document.querySelectorAll("td a, td a *").forEach((a) => {
    if (!visible(a) || a.matches("a.btn, a.btn *")) return;
    if (getComputedStyle(a).textDecorationLine.includes("underline")) out.push(`underlined link in a table cell: "${a.textContent.trim().slice(0, 40)}"`);
  });

  // Table rows / phone cards must never clip or overlap vertically.
  document.querySelectorAll("tbody").forEach((tbody) => {
    const rows = [...tbody.querySelectorAll(":scope > tr")].filter(visible);
    for (let i = 0; i < rows.length; i++) {
      const r = rows[i];
      if (getComputedStyle(r).display !== "table-row" && r.scrollHeight > r.clientHeight + 2) {
        out.push(`card row clips content (${r.scrollHeight}px > ${r.clientHeight}px): "${r.textContent.replace(/\s+/g, " ").trim().slice(0, 40)}"`);
        break;
      }
      if (i > 0 && r.getBoundingClientRect().top < rows[i - 1].getBoundingClientRect().bottom - 1) {
        out.push(`table rows overlap vertically: "${r.textContent.replace(/\s+/g, " ").trim().slice(0, 40)}"`);
        break;
      }
    }
  });

  // A list card on a phone stays compact (Hồ sơ, Kế hoạch, Biểu mẫu đã gửi): at most 200px, and the muted "Nhận … ·
  // Kế hoạch …" line must not spill into its neighbour.
  if (width <= 400) {
    document.querySelectorAll(".sheet-table tbody > tr, #plan-list tbody > tr, .table-stack tbody > tr").forEach((tr) => {
      if (!visible(tr)) return;
      const h = Math.round(tr.getBoundingClientRect().height);
      if (h > 200) out.push(`list card is ${h}px tall (max 200): "${tr.textContent.replace(/\s+/g, " ").trim().slice(0, 40)}"`);
    });
    document.querySelectorAll(".plan-table .c-recv, .plan-table .c-plan").forEach((td) => {
      if (visible(td) && td.scrollWidth > td.clientWidth + 1) out.push(`plan card line 2 is cut off: "${td.textContent.replace(/\s+/g, " ").trim()}"`);
    });
  }

  if (width >= 901) {
    document.querySelectorAll("table").forEach((table) => {
      if (!visible(table) || table.closest(".review-table-wrap, .review-table")) return;
      const rows = [...table.querySelectorAll("tbody > tr")].filter(visible);
      if (rows.length < 3) return;
      const hs = rows.map((r) => r.getBoundingClientRect().height).sort((a, b) => a - b);
      const median = hs[Math.floor(hs.length / 2)];
      rows.forEach((r) => {
        const h = r.getBoundingClientRect().height;
        if (h > median * 1.6) out.push(`table row is ${Math.round(h)}px, median ${Math.round(median)}px: "${r.textContent.replace(/\s+/g, " ").trim().slice(0, 40)}"`);
      });
    });
  }
  // Carbon interaction system checks:
  // 1) No button/.btn with border-radius > 0 or a box-shadow at rest (other than focus ring when focused).
  document.querySelectorAll("button, .btn, .icon-btn, .row-menu > summary").forEach((el) => {
    if (!visible(el)) return;
    const s = getComputedStyle(el);
    const radii = [s.borderTopLeftRadius, s.borderTopRightRadius, s.borderBottomRightRadius, s.borderBottomLeftRadius].map(px);
    if (radii.some((r) => r > 0.5)) {
      out.push(`button "${(el.textContent || el.getAttribute("aria-label") || el.className).trim().slice(0, 30)}" has border-radius ${s.borderRadius}`);
    }
    const focused = document.activeElement === el;
    const openMenu = el.matches(".row-menu[open] > summary");
    if (!focused && !openMenu && s.boxShadow && s.boxShadow !== "none") {
      out.push(`button "${(el.textContent || el.getAttribute("aria-label") || el.className).trim().slice(0, 30)}" has decorative box-shadow: ${s.boxShadow}`);
    }
  });

  // 2) Every icon-only button has an accessible name (aria-label / aria-labelledby / visible text).
  document.querySelectorAll("button, a.icon-btn, .row-menu > summary").forEach((el) => {
    if (!visible(el)) return;
    const text = el.textContent.replace(/\s+/g, " ").trim();
    const label = (el.getAttribute("aria-label") || "").trim();
    const labelledBy = (el.getAttribute("aria-labelledby") || "").trim();
    if (!text && !label && !labelledBy) {
      out.push(`icon-only button (${el.tagName.toLowerCase()}.${el.className}) has no accessible name`);
    }
  });

  // 3) At most one primary-variant button visible per page area (page header, each card/panel).
  const areas = [
    ...document.querySelectorAll(".page-header, .review-head, .plan-head, .card, .line-panel.is-open, .tab-panel:not([hidden])"),
  ];
  const seenPrimaryContainers = new Set();
  areas.forEach((area) => {
    if (!visible(area)) return;
    // Count only primary buttons whose closest area container is this exact area (prevents double-counting nested panels).
    const primaries = [...area.querySelectorAll(".btn--primary")].filter((btn) => {
      if (!visible(btn)) return false;
      const closest = btn.closest(".page-header, .review-head, .plan-head, .card, .line-panel.is-open, .tab-panel:not([hidden])");
      return closest === area;
    });
    if (primaries.length > 1 && !seenPrimaryContainers.has(area)) {
      seenPrimaryContainers.add(area);
      out.push(`area "${area.className}" has ${primaries.length} visible primary buttons: ${primaries.map((b) => b.textContent.trim()).join(", ")}`);
    }
  });

  // 4) Links for navigation: flag .btn elements that are <a> unless they are a file download or the page's primary CTA (and report allowed ones).
  const linkButtons = [];
  document.querySelectorAll("a.btn").forEach((a) => {
    if (!visible(a)) return;
    const label = a.textContent.replace(/\s+/g, " ").trim();
    const isDownload = a.hasAttribute("download");
    const isPrimaryCta = a.classList.contains("btn--primary");
    if (isDownload || isPrimaryCta) {
      linkButtons.push(`${label} (${isDownload ? "download" : "primary CTA"})`);
    } else {
      out.push(`navigation link styled as .btn: "${label}" -> ${a.getAttribute("href")}`);
    }
  });

  return { out, badges: badges.length, linkButtons };
}

// Library page: headings in order, cards per group, a status badge on each, "Dựng lại từ ảnh" on the rebuilt ones.
async function libraryProblems(page, user) {
  return page.evaluate((expected) => {
    const out = [];
    const groups = [...document.querySelectorAll(".form-group")].map((g) => ({ title: g.querySelector(".form-group__title").textContent.trim(), cards: [...g.querySelectorAll(".form-card")] }));
    if (groups.map((g) => g.title).join("|") !== expected.map((e) => e[0]).join("|")) out.push(`library headings are ${groups.map((g) => g.title)}`);
    groups.forEach((g, i) => {
      if (expected[i] && g.cards.length !== expected[i][1]) out.push(`${g.title} has ${g.cards.length} cards, expected ${expected[i][1]}`);
      g.cards.forEach((c) => {
        const badge = c.querySelector(".status-text");
        if (!badge || !badge.querySelector("svg") || badge.textContent.trim() !== g.title) out.push(`card "${c.querySelector(".form-card__title").textContent.trim()}" has no status icon + "${g.title}"`);
        const img = c.querySelector(".form-card__preview");
        if (!img.complete || img.naturalWidth === 0) out.push(`preview of "${c.dataset.form}" did not load`);
      });
    });
    const rebuilt = [...document.querySelectorAll(".form-card__origin")].map((e) => e.textContent.trim());
    if (rebuilt.length !== 3 || rebuilt.some((t) => t !== "Dựng lại từ ảnh")) out.push(`rebuilt notes: ${rebuilt}`);
    return out;
  }, LIBRARY[user]);
}

// The unlocked Trợ giúp icon: visible at every width, one menu item, the other three icons still locked.
async function helpProblems(page, width) {
  const out = [];
  const help = page.locator("#tour-help");
  if (!(await help.isVisible())) return ["Trợ giúp icon is not visible"];
  const locked = await page.locator(".topbar-actions [aria-disabled=true]:visible").count();
  if (width > 900 && locked !== 3) out.push(`${locked} locked icons visible, expected 3`);
  if (width <= 900 && locked !== 0) out.push(`${locked} locked icons visible on a phone, expected 0`);
  if (/sắp có/.test((await help.getAttribute("data-tooltip")) + (await help.getAttribute("aria-label")))) out.push("Trợ giúp still says sắp có");
  await help.click();
  const items = await page.locator(".topbar-help [role=menuitem]").allTextContents();
  if (items.length !== 1 || items[0].trim() !== "Xem hướng dẫn") out.push(`help menu items: ${JSON.stringify(items)}`);
  const panel = await page.locator(".topbar-help .row-menu__panel").boundingBox();
  if (!panel || panel.x < 0 || panel.x + panel.width > width) out.push("help menu leaves the window");
  await page.keyboard.press("Escape");
  if (await page.locator(".topbar-help[open]").count()) out.push("Esc did not close the help menu");
  return out;
}

// A print page: its own @page rule, one sheet per paper of the right size, a print button, Vietnamese only.
async function printProblems(page, slug, spec, width) {
  return page.evaluate(({ spec, width }) => {
    const out = [];
    const mm = (px) => Math.round((px / 96) * 25.4);
    const sheets = [...document.querySelectorAll(".sheet")];
    if (sheets.length !== spec.sheets) out.push(`${sheets.length} sheets, expected ${spec.sheets}`);
    sheets.forEach((s) => {
      const r = s.getBoundingClientRect();
      if (Math.abs(mm(r.width) - spec.w) > 1 || Math.abs(mm(r.height) - spec.h) > 1) out.push(`sheet is ${mm(r.width)}x${mm(r.height)} mm, expected ${spec.w}x${spec.h}`);
    });
    const css = [...document.querySelectorAll("style")].map((s) => s.textContent).join("");
    if (!new RegExp(`@page\\s*\\{\\s*size:\\s*A4 ${spec.w > spec.h ? "landscape" : "portrait"}; margin: 0;`).test(css)) out.push("no @page rule for the paper");
    const print = document.querySelector("button.print");
    if (!print || print.textContent.trim() !== "In biểu mẫu") out.push("print button is missing");
    else if (getComputedStyle(print).borderRadius !== "0px") out.push("print button has a radius");
    if (!document.querySelector('a.back[href="/office/forms"]')) out.push("no link back to the library");
    if (document.documentElement.scrollWidth > width) out.push(`page scrolls sideways (${document.documentElement.scrollWidth}px in ${width}px)`);
    const text = document.body.innerText;
    const english = text.match(/(?<![\p{L}_])(ok|done|pending|failed|error|true|false|null|None|undefined|NaN)(?![\p{L}_])/gu); // OK is a column of the paper forms
    if (english) out.push(`English or internal words: ${[...new Set(english)]}`);
    return out;
  }, { spec, width });
}

(async () => {
  const browser = await chromium.launch(exe ? { executablePath: exe } : {});
  let failures = 0, pages = 0;
  for (const [size, viewport] of Object.entries(SIZES)) {
    for (const [user, paths] of Object.entries(PAGES)) {
      const context = await browser.newContext({ viewport, deviceScaleFactor: 1, locale: "en-US" });
      const page = await context.newPage();
      if (user) {
        await page.goto(`${base}/login`);
        await page.fill("#username", user); await page.fill("#password", "walkthrough");
        await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
      }
      for (const p of paths) {
        await page.goto(base + p); await page.mouse.move(1, 1); await page.waitForTimeout(500); // nothing hovered: links are measured at rest
        const { out: found, badges, linkButtons } = await page.evaluate(measure, viewport.width);
        if (p === "/office/forms" && LIBRARY[user]) found.push(...await libraryProblems(page, user));
        if (user === "moi") { // the context closes with the tour unfinished, so the account stays unseen for the next size
          if (!(await page.locator(".tour__card[role=dialog][aria-modal=true]").count())) found.push("the tour did not start by itself");
        }
        if (user === "minh" && p === "/office") found.push(...await helpProblems(page, viewport.width));
        pages++;
        const note = linkButtons && linkButtons.length ? `  [a.btn: ${linkButtons.join("; ")}]` : "";
        console.log(`${found.length ? "FAIL" : "ok  "} ${size.padStart(4)} ${p}  (${badges} badges)${note}`);
        found.forEach((f) => { console.log(`       ${f}`); failures++; });
      }
      if (user === "minh") {
        for (const [slug, spec] of Object.entries(PRINT_PAGES)) {
          await page.goto(`${base}/office/forms/${slug}`); await page.waitForTimeout(300);
          const found = await printProblems(page, slug, spec, viewport.width);
          pages++;
          console.log(`${found.length ? "FAIL" : "ok  "} ${size.padStart(4)} /office/forms/${slug}  [print page]`);
          found.forEach((f) => { console.log(`       ${f}`); failures++; });
        }
      }
      await context.close();
    }
  }
  for (const [size, cfg] of Object.entries(EXTRA_SIZES)) {
    const context = await browser.newContext({ viewport: { width: cfg.width, height: cfg.height }, deviceScaleFactor: 1, locale: "en-US" });
    const page = await context.newPage();
    await page.goto(`${base}/login`);
    await page.fill("#username", cfg.user); await page.fill("#password", "walkthrough");
    await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
    for (const p of cfg.paths) {
      await page.goto(base + p); await page.mouse.move(1, 1); await page.waitForTimeout(500);
      const { out: found, badges, linkButtons } = await page.evaluate(measure, cfg.width);
      pages++;
      const note = linkButtons && linkButtons.length ? `  [a.btn: ${linkButtons.join("; ")}]` : "";
      console.log(`${found.length ? "FAIL" : "ok  "} ${size.padStart(4)} ${p}  (${badges} badges)${note}`);
      found.forEach((f) => { console.log(`       ${f}`); failures++; });
    }
    await context.close();
  }

  // Interactive KHSX uploader check (auto upload, Lystiger 2026-12-13): no Tải lên button; a wrong file shows an inline
  // error and sends nothing; × removes it; a valid .xlsx is sent at once, exactly once, while its item says it is sending.
  {
    const context = await browser.newContext({ viewport: SIZES[1440], deviceScaleFactor: 1, locale: "en-US" });
    const page = await context.newPage();
    await page.goto(`${base}/login`);
    await page.fill("#username", "minh"); await page.fill("#password", "walkthrough");
    await Promise.all([page.waitForNavigation(), page.click("form[action='/login'] button[type=submit]")]);
    await page.goto(`${base}/office/plans`);
    await page.waitForTimeout(300);
    const upProblems = [];
    const inputSel = "#plan-file";
    let postCount = 0;
    await page.route("**/office/plans/upload", async (route) => {
      postCount++;
      await new Promise((r) => setTimeout(r, 400));
      await route.fulfill({ status: 303, headers: { Location: "/office/plans?uploaded=1" } });
    });
    if (await page.locator("form.plan-upload button[type=submit]:visible").count()) upProblems.push("KHSX uploader shows a submit button");

    await page.setInputFiles(inputSel, { name: "bad.txt", mimeType: "text/plain", buffer: Buffer.from("not xlsx") });
    await page.waitForTimeout(150);
    if (!(await page.isVisible(".cds-file-item__error"))) upProblems.push("KHSX invalid file did not show inline .cds-file-item__error");
    if (postCount) upProblems.push("KHSX invalid file was sent");
    await page.click(".cds-file-item__remove");
    await page.waitForTimeout(100);
    if (await page.locator(".cds-file-item").count() !== 0) upProblems.push("clicking × did not remove file item");

    // A valid file goes once: ui.js marks the form as submitting, so a second pick or click is refused.
    await Promise.all([page.waitForNavigation(), page.setInputFiles(inputSel, {
      name: "KHSX_test_fixture.xlsx",
      mimeType: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
      buffer: Buffer.from("PK\x03\x04fake-xlsx-content"),
    })]);
    await page.waitForTimeout(200);
    if (postCount !== 1) upProblems.push(`a valid file sent ${postCount} POST requests (expected 1)`);
    if (!page.url().includes("uploaded=1")) upProblems.push(`no redirect after upload (${page.url()})`);

    pages++;
    console.log(`${upProblems.length ? "FAIL" : "ok  "} 1440 /office/plans [uploader interaction: ${postCount} POST]`);
    upProblems.forEach((f) => { console.log(`       ${f}`); failures++; });
    await context.close();
  }

  await browser.close();
  console.log(`${pages} page checks, ${failures} problems`);
  process.exit(failures ? 1 : 0);
})();
