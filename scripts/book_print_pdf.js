// Prints the worksheet page made by scripts/book_print_proof.py: A4 with the worksheet's orientation and margins,
// zoomed like Excel's "fit to 1 page wide by 1 tall" (the smaller of the width and height ratios, measured here).
//   node scripts/book_print_pdf.js <html> <pdf> <portrait|landscape> <left in> <right in> <top in> <bottom in>
const { chromium } = require("playwright");
const [html, pdf, orientation, left, right, top, bottom] = process.argv.slice(2);
const A4 = { portrait: [595.3, 841.9], landscape: [841.9, 595.3] }[orientation];

(async () => {
  const browser = await chromium.launch();
  const page = await browser.newPage();
  await page.goto("file://" + require("path").resolve(html));
  await page.evaluate(() => document.fonts.ready);
  const availW = A4[0] - (Number(left) + Number(right)) * 72;
  const availH = A4[1] - (Number(top) + Number(bottom)) * 72;
  const size = await page.evaluate(() => {
    const box = document.querySelector("#fit table").getBoundingClientRect();
    return { w: box.width * 0.75, h: box.height * 0.75 };  // CSS px to points
  });
  const zoom = Math.floor(Math.min(1, availW / size.w, availH / size.h) * 100) / 100;  // Excel prints a whole percent
  await page.evaluate((z) => {
    const fit = document.querySelector("#fit");
    fit.style.transform = `scale(${z})`;
    const t = fit.querySelector("table").getBoundingClientRect();
    const stage = document.querySelector("#stage");
    stage.style.width = `${t.width}px`; stage.style.height = `${t.height}px`;
    stage.style.margin = "0 auto"; stage.style.overflow = "hidden";  // horizontally centred, as the worksheet asks
  }, zoom);
  await page.pdf({ path: pdf, preferCSSPageSize: true, printBackground: true });
  const pages = require('fs').readFileSync(pdf).toString('latin1').match(/\/Type\s*\/Page[^s]/g).length;
  console.log(`pages ${pages}, content ${size.w.toFixed(0)} x ${size.h.toFixed(0)} pt, available ${availW.toFixed(0)} x ${availH.toFixed(0)} pt, zoom ${zoom.toFixed(3)}`);
  await browser.close();
})().catch((error) => { console.error(error); process.exit(1); });
