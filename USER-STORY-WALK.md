# User Story Walk: Weight Check Slice 1 (Decision 013 Part 2)

- **Target commit:** `d3b6f7e` (`main`, PR #71 — weight check slice 1)
- **Branch:** `test/weight-story-walk`
- **Story spine:** `LysStack/projects/hasc-ocr/weight-check-story.md` (steps 2–8)
- **Spec reference:** `LysStack/projects/hasc-ocr/weight-check-spec.md` (r5: K9, K14 b as amended, K16)
- **Runner:** `PYTHONPATH=. /data/Projects/products/HASC-OCR/.venv/bin/python scripts/weight_story_walk.py`
- **Viewports walked:** `1440×900` (desktop) and `375×812` (mobile, touch enabled), each in an isolated scratch database with real SQLite migrations (`001`–`016`), real FastAPI web app on `127.0.0.1` (without `HASC_WORKER_ENV` / `HASC_KNOWN_NAMES`), and real worker `Loop` (with `HASC_WORKER_ENV` customer aliases).
- **Repeatability:** Run twice back-to-back (`Run 1` and `Run 2` exited `0` with identical row counts, status labels, queue transitions, and worker write counts at both widths; temp scratch folders deleted cleanly).

## Direct Answer: What Does the Status Cell Show Right After a Save, Before the Worker Rechecks?

- **After an inline `Lưu` on a previously checked sheet (Step 5):**
  The browser saves via `POST /api/sheets/1/review`, redirects to `/office/sheets/1?saved=1`, and shows the toast `"Đã lưu: 1 giá trị thay đổi. Biểu mẫu vẫn đang kiểm tra."`. **The status cell STILL shows the old pre-save result verbatim:** `"vượt ngưỡng · chưa đọc lại"`. Clicking/tapping it opens the **old popover** (`"Mục tiêu 49,7 kg · thực tế 40 kg (−9,70 kg, −19,5%)"`), directly contradicting the `"49,7"` now stored in the row's `Sau trừ bì` input. There is no `"đang kiểm lại"`, no reset to `"chưa kiểm"`, and no message telling the user to reload after a few seconds.
- **After an Excel upload on a previously unchecked 50-day-old sheet (Step 7):**
  The browser posts to `POST /office/sheets/2/excel`, redirects to `/office/sheets/2?corrected=1`, and shows the toast `"Đã lưu bản sửa: 1 giá trị thay đổi. Biểu mẫu chuyển sang Đã kiểm tra."`. **Every status cell STILL shows `"chưa kiểm"`** until the worker drains `weight_recheck` and the user reloads the page.
- **After an R8 plan-line edit on Kế hoạch (Step 8):**
  Saving `"49,2"` on `/office/plans/1` shows `"Đã lưu số đã sửa."`, queues nothing in `weight_recheck` (per K14 c), and leaves Hồ sơ showing `"không kiểm được: chưa có kế hoạch"` (popover `"KHSX 12.26 · Kiểm lúc ..."`) across normal worker passes until the next 10-minute sweep runs and the user reloads Hồ sơ.

## Walk Fixture and Choices

All names, plans, sheets, photos, and accounts are completely fictional:

- **Account:** `lan` (role `employee`).
- **Worker-only alias map (`known_names.json` via `HASC_WORKER_ENV`):** `"Bao bì Minh Khang"` and `"MK Plastic"` → canonical `"Minh Khang"`. The FastAPI web process is started without `HASC_WORKER_ENV` or `HASC_KNOWN_NAMES`, matching production (K14 b).
- **KHSX plan file (`KHSX 12.26.xlsx`, saved 55 days before run time, imported by `Loop.step()`):** 8 lines on machine `T6` covering 1-line `ok` (`Minh Khang` 49,7 kg; `Nhựa Hải Đăng` 69,5 kg; `Bao bì Phương Đông` 49,7 kg), 2 agreeing lines within 1% (`Đóng gói Việt Tâm` 46,0 & 46,3 kg → median 46,15 kg), 2 disagreeing lines >1% (`Thương mại Hưng Thịnh` 49,7 & 59,5 kg), and 1 `ask` / rule 9 line (`Công nghiệp Sao Bắc` printed 62 kg vs formula 48,8 kg, used in Step 8).
- **Sheet 1 (`T6 · Ca 1 · Trang 1`, Zalo photo 2 hours old, 20 rolls):** 18 rows read through `Loop.step()` → `process_job` → `_finalize_read` → `weight_runner.check_sheet` (with aliases), including alias customer `Bao bì Minh Khang`, two rolls sharing roll code `"06"` (`63` kg `over_limit` vs `69,8` kg `ok`), `no_rule/plan_conflict`, `no_rule/no_plan` (both `ask` line and absent customer), `incomplete/net_kg` (`doubt` flag), and `incomplete/length_ditto` (`11` under `1000`). Row 19 (`no_photo_time`) is added without a photo and checked once; row 20 is added after that check so Step 3 also shows `"chưa kiểm"`.
- **Sheet 2 (`T6 · Ca 2 · Trang 1`, Zalo photo 50 days old, `status = reviewed`, 4 rolls for `Bao bì Phương Đông`):** Outside the 45-day startup sweep window, so all 4 rows start with 0 checks (`"chưa kiểm"`).
- **Script choices where unspecified:**
  1. Anchored synthetic timestamps relative to the current UTC clock so wait times (`Vừa xong`) and the 45-day sweep boundary remain valid on any rerun date.
  2. Ran two fresh, independent scratch databases (one for `1440×900`, one for `375×812`) so mobile touch interactions are exercised end-to-end rather than passively screenshotted.
  3. Added `02b-step3-sheet-detail-bottom-<width>.png` scrolled to row 20 because `.review-table-wrap` scrolls vertically and rows 16–20 sit below the fold in `02-step3-sheet-detail-<width>.png`.
  4. Added a 300 ms settle delay after toast insertion so CSS fade-in animations finish before screenshots.
  5. Used Playwright's system Chromium fallback (`/usr/bin/chromium`) when the Playwright package's cached headless-shell build is absent on the host.

---

## Step 2 — Chị Lan mở Hồ sơ, tìm tờ vừa đọc (`/office/sheets`)

- **Clicked:** Logged in at `/login` as `lan`, navigated to `/office/sheets`.
- **Screen showed (exact Vietnamese text):**
  - Heading: `"Quản lý biểu mẫu sản xuất"` / subtitle `"Biểu mẫu Cần kiểm tra, Đang kiểm tra và Lỗi (ưu tiên quá hạn lên đầu)"`
  - Summary tiles: `"Tổng biểu mẫu 1"`, `"Cần kiểm tra 1"`, `"Đang kiểm tra 0"`, `"Lỗi 0"`
  - Filter bar: `"Máy: Tất cả máy"`, `"Ngày sản xuất"`, `"Ca: Tất cả ca"`, `"Trạng thái: Cần xử lý"`, `"Lọc"`, `"Làm mới"`
  - Sheet row: `"T6"` · `"14/12/2026"` · `"Ca 1"` · `"Trang 1"` · `"Cần kiểm tra"` · `"-"` · `"Vừa xong"` · `"Xem"`
- **Screenshots:**
  - `evidence/weight-story-walk/01-step2-sheet-list-1440.png`
  - `evidence/weight-story-walk/01-step2-sheet-list-375.png`
- **First-time office user notes (hesitations & gaps):**
  - Nothing on the list hints that this sheet has **3 rolls over the weight limit**, 4 uncheckable rows, and 3 incomplete rows. It looks identical to a routine `"Cần kiểm tra"` sheet. If 10 sheets arrive after a shift change, chị Lan cannot tell which sheet has weight problems without opening each one.
  - `"Trưởng ca tải lên"` displays `"-"` for a Zalo-submitted sheet. That is pre-existing, but if she is looking specifically for the photo anh Tuấn just sent in Zalo, the dash gives her no sender cue.

---

## Step 3 — Chị mở tờ đó và nhìn cột kiểm cân (`/office/sheets/1`)

- **Clicked:** Clicked `"Xem"` on the `T6 · 14/12/2026 · Ca 1 · Trang 1` row.
- **Screen showed (exact Vietnamese text):**
  - Heading & chips: `"Biểu mẫu 14/12/2026 · Ca 1 · Trang 1"`, `"Cần kiểm tra"`, `"1 ô cần kiểm tra"`
  - Tabs & toolbar: `"Các cuộn 20"`, `"Thông tin"`, `"Lịch sử 1"`, `"Ô cần kiểm tra tiếp 1/1"`
  - Table column header: `"Kiểm tra trọng lượng"` (column 2, right after `"#"`)
  - All 20 rows rendered with their exact status labels:
    - Rows 1, 2, 4, 5, 7 (roll `06`), 8, 9, 10, 18: `"OK"`
    - Rows 3, 6 (roll `06`), 11: `"vượt ngưỡng · chưa đọc lại"`
    - Rows 12, 13: `"không kiểm được: kế hoạch lệch nhau"`
    - Rows 14, 15: `"không kiểm được: chưa có kế hoạch"`
    - Row 16 (`net_kg = 69,5` flagged `doubt`): `"chưa kiểm được: thiếu Sau trừ bì"`
    - Row 17 (`length_mm = 11` below `1000`): `"chưa kiểm được: Dài có thể là dấu chép xuống"`
    - Row 19 (no photo): `"chưa kiểm được: không rõ ảnh"`
    - Row 20 (unchecked): `"chưa kiểm"`
  - Verified two rows sharing roll code `"06"` show independent results: row 6 is `"vượt ngưỡng · chưa đọc lại"` (`63 kg`), row 7 is `"OK"` (`69,8 kg`).
  - Table viewport vs scroll width: `540 px / 2024 px` at 1440 px; `315 px / 2024 px` at 375 px.
- **Screenshots:**
  - `evidence/weight-story-walk/02-step3-sheet-detail-1440.png` (rows 1–15)
  - `evidence/weight-story-walk/02b-step3-sheet-detail-bottom-1440.png` (rows 7–20)
  - `evidence/weight-story-walk/02-step3-sheet-detail-375.png` (rows 1–14)
  - `evidence/weight-story-walk/02b-step3-sheet-detail-bottom-375.png` (rows 8–20)
- **First-time office user notes (hesitations & gaps):**
  - **Misleading header count:** The top badge says `"1 ô cần kiểm tra"` and `"Ô cần kiểm tra tiếp 1/1"`, which only counts the single AI `doubt` cell (row 16) and ignores the 3 `"vượt ngưỡng · chưa đọc lại"` rolls. Pressing `F8` jumps straight to row 16 and never visits rows 3, 6, or 11.
  - **Confusing label `"vượt ngưỡng · chưa đọc lại"`:** Without training, `"chưa đọc lại"` is opaque. Does it mean chị Lan hasn't re-read the row yet, or that she needs to press a button to trigger a re-read? (In reality it means slice 2's AI second read is not built yet.)
  - **Three near-identical Vietnamese prefixes:** `"chưa kiểm"` (empty circle), `"chưa kiểm được: ..."` (orange dashed circle), and `"không kiểm được: ..."` (grey dashed circle) read almost identically at scanning speed.
  - **Inaccurate reason text on flagged cells:** Row 16 says `"chưa kiểm được: thiếu Sau trừ bì"`, yet the cell `Sau trừ bì` clearly contains `"69,5"` (it is flagged `"AI chưa chắc"`, not empty). Telling a user a value is `"thiếu"` when a number is visibly typed there causes immediate confusion.
  - **Rows 16–20 hidden below internal scroll:** Even on a 1440 px desktop screen, `.review-table-wrap` clips at row 15 with no weight-summary count above the table, so problems near the bottom of a 20-roll sheet are easy to miss.
  - **Severe horizontal-scroll friction, especially at 375 px:**
    - At `1440 px` (`540 px` table pane), only `#`, `Kiểm tra trọng lượng`, `Máy`, `Khách hàng`, and half of `Loại màng` fit. `Mã cuộn` and `Sau trừ bì` are off to the right.
    - At `375 px` (`315 px` table pane), `Kiểm tra trọng lượng` and `Máy` consume almost the entire width, leaving only 2–3 characters of `Khách hàng` (`"Bao"`, `"Nhự"`, `"Đón"`, `"Thư"`, `"Côn"`). Scrolling right to see the customer name or edit `Sau trừ bì` pushes `Kiểm tra trọng lượng` completely out of view (it is not sticky).
  - **No legend for weight icons:** The legend above the table explains the 5 cell-flag colours (`AI chưa chắc`, `Sai quy tắc`, `Không đọc được`, `Chưa lưu`, `Chép xuống`) but says nothing about the weight-check icons or that clicking a status opens details.

---

## Step 4 — Chị bấm vào một dòng vượt ngưỡng để hiểu vì sao (popover)

- **Clicked:** Clicked (1440 px) / tapped (375 px) the status text `"vượt ngưỡng · chưa đọc lại"` on row 3 (`Bao bì Minh Khang`, roll `03`, `net_kg = 40`).
- **Screen showed (exact Vietnamese text):**
  - Open `.wc__pop` popover (stayed inside viewport at both widths: `in_viewport = true`):
    - `"Mục tiêu 49,7 kg · thực tế 40 kg (−9,70 kg, −19,5%)"`
    - `"Ngưỡng: 5% hoặc 1 kg, lấy số lớn hơn"`
    - `"KHSX 12.26 · dòng 12"`
    - `"Kiểm lúc 14/12/2026 23:01"` (375 px run: `23:02`)
  - Also observed on other rows' popovers:
    - 2 agreeing lines (row 9): `"Mục tiêu 46,15 kg · thực tế 46,2 kg (+0,05 kg, +0,1%)"`, `"KHSX 12.26 · 2 dòng"`
    - Conflict (row 12): `"KHSX 12.26 · 2 dòng"`, `"Kiểm lúc ..."` (does not name which 2 lines conflicted)
    - Unconfirmed `ask` plan line (row 14): `"KHSX 12.26"`, `"Kiểm lúc ..."` (does not mention row 18 or that the line is awaiting R8 review)
- **Screenshots:**
  - `evidence/weight-story-walk/03-step4-popover-over-limit-1440.png`
  - `evidence/weight-story-walk/03-step4-popover-over-limit-375.png`
- **First-time office user notes (hesitations & gaps):**
  - **Low discoverability on touch screens:** Until hovered or tapped, the status text has no border, chevron, info icon, or underline. Only after clicking/hovering does a dotted underline appear. On a 375 px phone (no hover), nothing hints that `"vượt ngưỡng · chưa đọc lại"` is clickable.
  - **No link to the KHSX line and no next-step guidance:** `"KHSX 12.26 · dòng 12"` is plain text, not a link to `/office/plans/1#line-...`. The popover tells her the numbers clearly, which is good, but gives no clue what to do next (check the photo and edit `Sau trừ bì`, or open `Kế hoạch` to verify the plan line).
  - **Weak diagnostics on `no_rule` popovers:** For `"kế hoạch lệch nhau"`, `"KHSX 12.26 · 2 dòng"` hides which two row numbers disagreed. For row 14 (`Công nghiệp Sao Bắc`), `"không kiểm được: chưa có kế hoạch"` with popover `"KHSX 12.26"` sounds like the customer is missing from the plan, even though line 18 exists and simply needs R8 confirmation.

---

## Step 5 — Chị sửa số cân sai (`40` → `49,7`) ngay trên trang và bấm `Lưu` (TRƯỚC khi worker chạy)

- **Clicked:** Scrolled row 3 horizontally to `Sau trừ bì` (`net_kg`), replaced `"40"` with `"49,7"`, clicked `"Lưu"` (`POST /api/sheets/1/review`). Did **not** run worker drain yet.
- **Screen showed (exact Vietnamese text, BEFORE worker drain):**
  - URL redirected to `/office/sheets/1?saved=1`; sheet chip changed from `"Cần kiểm tra"` to `"Đang kiểm tra"`; `"Lịch sử"` count increased from `1` to `3`.
  - Toast banner: `"Đã lưu: 1 giá trị thay đổi. Biểu mẫu vẫn đang kiểm tra."`
  - Database queue (`weight_recheck`): `[1]` (sheet 1 queued, not yet drained).
  - Row 3 `Sau trừ bì` input: `"49,7"`.
  - **Row 3 status cell:** STILL `"vượt ngưỡng · chưa đọc lại"`!
  - **Row 3 popover (opened right after save):** STILL `"Mục tiêu 49,7 kg · thực tế 40 kg (−9,70 kg, −19,5%)"`, `"Ngưỡng: 5% hoặc 1 kg, lấy số lớn hơn"`, `"KHSX 12.26 · dòng 12"`, `"Kiểm lúc 14/12/2026 23:01"`.
  - Row 20: STILL `"chưa kiểm"`.
- **Screenshots:**
  - `evidence/weight-story-walk/04-step5-after-save-before-drain-1440.png`
  - `evidence/weight-story-walk/04-step5-after-save-before-drain-375.png`
- **First-time office user notes (hesitations & gaps):**
  - **Biggest hesitation point in the entire walk:** Right after chị Lan corrects `40` to `49,7` and sees the green confirmation `"Đã lưu: 1 giá trị thay đổi"`, the status cell still warns `"vượt ngưỡng · chưa đọc lại"` and the popover still insists `"thực tế 40 kg"`.
  - A first-time user will assume either: (a) her edit did not actually save, (b) the weight check is broken, or (c) `"Lưu"` does not recheck weights and she must press `"Xác nhận"` instead.
  - Nothing on screen mentions `"đang kiểm lại"`, nothing shows a pending icon, and nothing advises her to wait a few seconds and reload the page.
  - Also noticeable on 375 px: the toast overlaps the top of the `Các cuộn / Thông tin / Lịch sử` tab bar while visible.

---

## Step 6 — Worker chạy `drain` (có bảng alias) và chị tải lại trang sau vài giây

- **Clicked:** Worker ran `Loop.step()` (+15 s; `weight_runner.drain` ran with worker-only alias map `"Bao bì Minh Khang"` → `"Minh Khang"`, no sweep). Chị Lan reloaded `/office/sheets/1` and clicked row 3's status cell.
- **Screen showed (exact Vietnamese text, AFTER drain + reload):**
  - Worker output: `Weight recheck: 2 written, 0 failed` (`unchanged = 18`, queue `[]`).
  - **Row 3 status cell:** changed from `"vượt ngưỡng · chưa đọc lại"` → **`"OK"`**!
  - **Row 3 popover:** `"Mục tiêu 49,7 kg · thực tế 49,7 kg (+0,00 kg, +0,0%)"`, `"Ngưỡng: 5% hoặc 1 kg, lấy số lớn hơn"`, `"KHSX 12.26 · dòng 12"`, `"Kiểm lúc 14/12/2026 23:02"`.
  - **Row 20 status cell:** changed from `"chưa kiểm"` → **`"OK"`** (drain rechecked all rows of the sheet; rows 1–2 and 4–19 remained unchanged).
- **Screenshots:**
  - `evidence/weight-story-walk/05-step6-after-drain-reload-1440.png`
  - `evidence/weight-story-walk/05-step6-after-drain-reload-375.png`
- **First-time office user notes (hesitations & gaps):**
  - **No cue to reload and no auto-refresh:** Unlike `/office/sheets` (which polls every 5 s with HTMX), `/office/sheets/{id}` never refreshes the weight column on its own. Chị Lan only discovers the fix worked if she thinks to press F5 / reload after waiting.
  - **Wait time is unpredictable and uncommunicated:** During an active batch of AI photo reads, the worker loop finishes reads before the next pass drains `weight_recheck`, so "vài giây" can stretch to minutes with no progress indicator.
  - **Minute-only timestamp:** When drain runs in the same minute as the previous check (observed in the 375 px run: both `"23:02"`), `"Kiểm lúc"` looks unchanged unless she reads `"thực tế 49,7 kg"` inside the popover.

---

## Step 7 — Chị sửa tờ cũ (50 ngày trước) bằng Excel (`/office/sheets/2`)

- **Clicked:**
  1. Opened `/office/sheets/2` (`Biểu mẫu 25/10/2026 · Ca 2 · Trang 1`, `Đã kiểm tra`, 4 rolls of `Bao bì Phương Đông`, 50 days old).
  2. Clicked `"Tải tệp Excel"`, edited row 1 `Sau trừ bì` from `41` to `49.7` in `Báo cáo` sheet.
  3. Switched to tab `"Thông tin"`, chose the edited `.xlsx` under `"Sửa bằng Excel (cách cũ)"`, clicked `"Tải lên bản sửa"` (`POST /office/sheets/2/excel`).
  4. Captured screen **before** worker drain.
  5. Ran `Loop.step()` (+15 s; `drain` only, no 45-day limit per K14 b), then reloaded `/office/sheets/2`.
- **Screen showed (exact Vietnamese text):**
  - **Before upload:** Heading `"Biểu mẫu 25/10/2026 · Ca 2 · Trang 1"`, status `"Đã kiểm tra"`. All 4 rows showed `"chưa kiểm"` (outside the 45-day startup sweep window).
  - **Right after upload, BEFORE drain (`/office/sheets/2?corrected=1`):**
    - Toast: `"Đã lưu bản sửa: 1 giá trị thay đổi. Biểu mẫu chuyển sang Đã kiểm tra."`
    - Queue (`weight_recheck`): `[2]`.
    - Row 1 `Sau trừ bì` updated to `"49,7"`, yet **all 4 status cells STILL showed `"chưa kiểm"`**.
  - **After drain + reload:**
    - Worker output: `Weight recheck: 4 written, 0 failed` (queue `[]`).
    - Row 1 (`49,7`): `"OK"` (popover: `"Mục tiêu 49,7 kg · thực tế 49,7 kg (+0,00 kg, +0,0%)"`, `"Ngưỡng: 5% hoặc 1 kg, lấy số lớn hơn"`, `"KHSX 12.26 · dòng 19"`, `"Kiểm lúc 14/12/2026 23:02"`).
    - Row 2 (`49,6`): `"OK"`.
    - Row 3 (`49,8`): `"OK"`.
    - Row 4 (`39`): `"vượt ngưỡng · chưa đọc lại"` (`"Mục tiêu 49,7 kg · thực tế 39 kg (−10,70 kg, −21,5%)"`).
- **Screenshots:**
  - `evidence/weight-story-walk/06-step7-old-sheet-before-excel-1440.png`
  - `evidence/weight-story-walk/06-step7-old-sheet-before-excel-375.png`
  - `evidence/weight-story-walk/07-step7-old-sheet-after-upload-before-drain-1440.png`
  - `evidence/weight-story-walk/07-step7-old-sheet-after-upload-before-drain-375.png`
  - `evidence/weight-story-walk/08-step7-old-sheet-after-drain-reload-1440.png`
  - `evidence/weight-story-walk/08-step7-old-sheet-after-drain-reload-375.png`
- **First-time office user notes (hesitations & gaps):**
  - **Upload form is tucked inside the `"Thông tin"` tab:** `"Tải tệp Excel"` sits prominently in the top header, but `"Sửa bằng Excel (cách cũ)"` is hidden on the second tab (`Thông tin`). A user who downloads the Excel from the `Các cuộn` tab has to hunt for where to upload it back.
  - **Same stale-status gap right after upload:** Immediately after uploading, every row still reads `"chưa kiểm"` with no `"đang kiểm lại"` hint or reload guidance.
  - **Toast phrasing on an already-reviewed sheet:** The sheet was already `"Đã kiểm tra"`, yet the toast still reads `"Biểu mẫu chuyển sang Đã kiểm tra."` (minor). On 375 px, the toast covers the page title (`Biểu mẫu 25/10/2026 · Ca 2 · Trang 1`).
  - **Whole-sheet check surprise:** Editing one roll on a 50-day-old sheet checks all 4 rows (intended per K14 b) and surfaces row 4 as `"vượt ngưỡng · chưa đọc lại"`. Useful, though there is no note explaining why previously `"chưa kiểm"` rows suddenly got checked after an edit.

---

## Step 8 — Chị sửa KL/cuộn trên một dòng kế hoạch (R8) rồi quay lại Hồ sơ (`/office/plans/1` → `/office/sheets/1`)

- **Clicked:**
  1. Opened `/office/plans/1` (`KHSX 12.26.xlsx`).
  2. Clicked the `"Cần xem lại"` row (`KHSX 12.26 · 18`, `T6`, `Công nghiệp Sao Bắc`, `45`, `1200`, `62 kg` vs `48,8 kg`, `+13,2 kg (+21,29%)`).
  3. In the slide-over panel (`Dòng 18`), focused `"Nhập giá trị khác"`, typed `"49,2"`, clicked `"Lưu xác nhận"` (`POST /office/plans/1/lines/{id}/correct`).
  4. Ran one normal worker pass (+15 s, `< 10 min`, no sweep) and returned to `/office/sheets/1` — inspected row 14 (`Công nghiệp Sao Bắc`).
  5. Advanced worker clock by 11 minutes (`>= 10 min` sweep interval), ran `Loop.step()` (`_weight_sweep`), and reloaded `/office/sheets/1` — inspected row 14 again.
- **Screen showed (exact Vietnamese text):**
  - **On `/office/plans/1?done=correct#line-...`:**
    - Toast: `"Đã lưu số đã sửa."`
    - Row status updated from `"Cần xem lại"` → `"Đã sửa: 49,2 kg"`.
    - Panel detail: `"Dòng 18"`, `"Đã sửa: 49,2 kg"`, `"Mục tiêu 49,2 kg"`, `"Đã sửa: 49,2 kg bởi lan, 14/12/2026 ..."`
  - **Back on `/office/sheets/1` BEFORE the 10-minute sweep (after a normal worker pass):**
    - Worker output: `0 written, 0 unchanged` (`weight_recheck` queue was empty `[]`).
    - **Row 14 status cell:** STILL `"không kiểm được: chưa có kế hoạch"`.
    - **Row 14 popover:** STILL `"KHSX 12.26"`, `"Kiểm lúc 14/12/2026 23:01"` (375 px: `23:02`).
  - **On `/office/sheets/1` AFTER the 10-minute sweep + reload:**
    - Worker output: `Weight sweep: 1 written, 0 failed` (`unchanged = 19`).
    - **Row 14 status cell:** updated to **`"OK"`**!
    - **Row 14 popover:** `"Mục tiêu 49,2 kg · thực tế 49,5 kg (+0,30 kg, +0,6%)"`, `"Ngưỡng: 5% hoặc 1 kg, lấy số lớn hơn"`, `"KHSX 12.26 · dòng 18"`, `"Kiểm lúc 14/12/2026 23:13"`.
- **Screenshots:**
  - `evidence/weight-story-walk/09-step8-plan-edit-1440.png`
  - `evidence/weight-story-walk/09-step8-plan-edit-375.png`
  - `evidence/weight-story-walk/10-step8-hoso-before-sweep-1440.png`
  - `evidence/weight-story-walk/10-step8-hoso-before-sweep-375.png`
  - `evidence/weight-story-walk/11-step8-hoso-after-sweep-1440.png`
  - `evidence/weight-story-walk/11-step8-hoso-after-sweep-375.png`
- **First-time office user notes (hesitations & gaps):**
  - **Disconnection from Hồ sơ to Kế hoạch:** On Hồ sơ, row 14 says `"không kiểm được: chưa có kế hoạch"` (popover `"KHSX 12.26"` only — no line number, no link). Chị Lan has to guess that she should open `Kế hoạch` → `KHSX 12.26.xlsx` and look for an unconfirmed `Cần xem lại` line for `Công nghiệp Sao Bắc`.
  - **Silent up-to-10-minute lag (HIGH hesitation):** After saving `"49,2"` on Kế hoạch, she gets `"Đã lưu số đã sửa."` with zero warning that Hồ sơ will not reflect the new target until the next 10-minute background sweep. Having just seen Step 6 update within seconds after a reload, she goes back to Hồ sơ, reloads once or twice, still sees `"không kiểm được: chưa có kế hoạch"`, and will reasonably assume her plan edit failed to match the roll.
  - **Toast overlap on 375 px:** On mobile, `"Đã lưu số đã sửa."` sits directly over the panel's `Thông tin / Công thức` tab bar while visible.

---

## Summary of Hesitation Points Found (Evidence for Verdict)

1. **Stale/contradictory status right after `Lưu` (Step 5) and Excel upload (Step 7):** Status cell stays `"vượt ngưỡng · chưa đọc lại"` (with old `"thực tế 40 kg"` popover) or `"chưa kiểm"` after a confirmed save; no `"đang kiểm lại"` indicator and no cue to wait and reload.
2. **Silent up-to-10-minute delay after R8 plan edit (Step 8):** No notice on Kế hoạch or Hồ sơ that plan edits wait for the 10-minute sweep rather than updating immediately.
3. **No weight-problem cue on `/office/sheets` list (Step 2) or in the sheet header count (Step 3):** `"1 ô cần kiểm tra"` and `F8` ignore the 3 `"vượt ngưỡng · chưa đọc lại"` rolls, and rows 16–20 sit below the internal table scroll fold.
4. **Opaque or misleading status wording without training (Step 3 & 4):**
   - `"vượt ngưỡng · chưa đọc lại"` does not explain what `"chưa đọc lại"` means.
   - `"chưa kiểm"`, `"chưa kiểm được: ..."`, and `"không kiểm được: ..."` are visually/verbally easy to confuse.
   - `"chưa kiểm được: thiếu Sau trừ bì"` fires even when `Sau trừ bì` has a number (`69,5`) flagged `"AI chưa chắc"`.
   - `"không kiểm được: chưa có kế hoạch"` on an unconfirmed `ask` plan line sounds like the customer is missing from the plan, and its popover omits the row number and link.
5. **Popover discoverability & missing plan links (Step 4):** No tap affordance on mobile (`375 px`); `"KHSX 12.26 · dòng 12"` is not a link; `"kế hoạch lệch nhau"` popover does not list which line numbers conflicted.
6. **Horizontal table readability on `375 px` (and narrow split at `1440 px`) (Step 3 & 5):** At `375 px`, `Kiểm tra trọng lượng` + `Máy` leave only 2–3 letters of `Khách hàng`; scrolling right to `Sau trừ bì` scrolls `Kiểm tra trọng lượng` off-screen.
7. **Excel upload form hidden on `"Thông tin"` tab (Step 7):** Download button is in the header, upload form (`"Sửa bằng Excel (cách cũ)"`) is inside a secondary tab.
8. **Mobile toast overlaps header / tab bar at `375 px` (Steps 5, 7, 8):** Fixed-top toast covers page heading or tab labels while displayed.
