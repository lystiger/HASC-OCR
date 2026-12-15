# User Story Walk: Weight Check Slice 1 (Decision 013 Part 2 — Wording & Pending Polish)

- **Branch:** `feat/weight-wording` (base `d3b6f7e` + story walk `0735f33`)
- **Story spine:** `LysStack/projects/hasc-ocr/weight-check-story.md` (steps 2–8)
- **Spec reference:** `LysStack/projects/hasc-ocr/weight-check-spec.md` (r5: K9, K14 b as amended, K16) + Lystiger wording/pending approval (2026-12-14)
- **Runner:** `PYTHONPATH=. /data/Projects/products/HASC-OCR/.venv/bin/python scripts/weight_story_walk.py`
- **Viewports walked:** `1440×900` (desktop) and `375×812` (mobile, touch enabled), each in an isolated scratch database with real SQLite migrations (`001`–`016`), real FastAPI web app on `127.0.0.1` (without `HASC_WORKER_ENV` / `HASC_KNOWN_NAMES`), and real worker `Loop` (with `HASC_WORKER_ENV` customer aliases).

## Direct Answer: What Does the Status Cell Show Right After a Save, Before and After the Worker Rechecks?

- **After an inline `Lưu` on a previously checked sheet (Step 5 → Step 6):**
  The browser saves via `POST /api/sheets/1/review`, redirects to `/office/sheets/1?saved=1`, and shows the toast `"Đã lưu: 1 giá trị thay đổi. Biểu mẫu vẫn đang kiểm tra."`. Because sheet `1` is in `weight_recheck`, **every row's `Cân` cell immediately shows `"Đang kiểm…"`** (neutral quarter-filled circle icon, no popover) in place of the old result. Once the worker drains `weight_recheck`, `review.js` polls `GET /api/sheets/1/weights` every 5 s and **swaps in the new labels and popovers in place without reloading the page**: row 3 turns from `"Đang kiểm…"` to `"OK"` (`"Kế hoạch 49,7 kg"` / `"Thực tế 49,7 kg"` / `"KHSX 12.26 · dòng 12"`), and row 20 turns `"OK"`, while an unsaved edit (`"49,65"`), input focus, and table scroll position remain untouched.
- **After an Excel upload on a previously unchecked 50-day-old sheet (Step 7):**
  The browser posts to `POST /office/sheets/2/excel`, redirects to `/office/sheets/2?corrected=1`, and shows `"Đã lưu bản sửa: 1 giá trị thay đổi. Biểu mẫu chuyển sang Đã kiểm tra."`. **All 4 `Cân` cells immediately show `"Đang kiểm…"`** (queue `[2]`), then auto-refresh in place without reload to `["OK", "OK", "OK", "Lệch cân"]` as soon as the worker drains `weight_recheck`.
- **After an R8 plan-line edit on Kế hoạch (Step 8 — unchanged, out of scope):**
  Saving `"49,2"` on `/office/plans/1` shows `"Đã lưu số đã sửa."`, queues nothing in `weight_recheck` (per K14 c), and leaves Hồ sơ showing `"Chưa có KH"` (popover `"KHSX 12.26"`) across normal worker passes until the next 10-minute sweep runs and the user reloads Hồ sơ.

## Walk Fixture and Choices

All names, plans, sheets, photos, and accounts are completely fictional:

- **Account:** `lan` (role `employee`).
- **Worker-only alias map (`known_names.json` via `HASC_WORKER_ENV`):** `"Bao bì Minh Khang"` and `"MK Plastic"` → canonical `"Minh Khang"`. The FastAPI web process is started without `HASC_WORKER_ENV` or `HASC_KNOWN_NAMES`, matching production (K14 b).
- **KHSX plan file (`KHSX 12.26.xlsx`, saved 55 days before run time, imported by `Loop.step()`):** 8 lines on machine `T6` covering 1-line `ok` (`Minh Khang` 49,7 kg row 12; `Nhựa Hải Đăng` 69,5 kg row 13; `Bao bì Phương Đông` 49,7 kg row 19), 2 agreeing lines within 1% (`Đóng gói Việt Tâm` 46,0 & 46,3 kg rows 14–15 → median 46,15 kg), 2 disagreeing lines >1% (`Thương mại Hưng Thịnh` 49,7 & 59,5 kg rows 16–17), and 1 `ask` / rule 9 line (`Công nghiệp Sao Bắc` printed 62 kg vs formula 48,8 kg row 18, used in Step 8).
- **Sheet 1 (`T6 · Ca 1 · Trang 1`, Zalo photo 2 hours old, 20 rolls):** 18 rows read through `Loop.step()` → `process_job` → `_finalize_read` → `weight_runner.check_sheet` (with aliases), including alias customer `Bao bì Minh Khang`, two rolls sharing roll code `"06"` (`63` kg `over_limit` vs `69,8` kg `ok`), `no_rule/plan_conflict`, `no_rule/no_plan` (both `ask` line and absent customer), `incomplete/net_kg` (`doubt` flag), and `incomplete/length_ditto` (`11` under `1000`). Row 19 (`no_photo_time`) is added without a photo and checked once; row 20 is added after that check so Step 3 also shows `"—"`.
- **Sheet 2 (`T6 · Ca 2 · Trang 1`, Zalo photo 50 days old, `status = reviewed`, 4 rolls for `Bao bì Phương Đông`):** Outside the 45-day startup sweep window, so all 4 rows start with 0 checks (`"—"`).

---

## Step 2 — Chị Lan mở Hồ sơ, tìm tờ vừa đọc (`/office/sheets`)

- **Clicked:** Logged in at `/login` as `lan`, navigated to `/office/sheets`.
- **Screen showed (exact Vietnamese text):**
  - Heading: `"Quản lý biểu mẫu sản xuất"`
  - Sheet row: `"T6"` · `"14/12/2026"` · `"Ca 1"` · `"Trang 1"` · `"Cần kiểm tra"` · `"-"` · `"Vừa xong"` · `"Xem"`
- **Screenshots:**
  - `evidence/weight-story-walk/01-step2-sheet-list-1440.png`
  - `evidence/weight-story-walk/01-step2-sheet-list-375.png`

---

## Step 3 — Chị mở tờ đó và nhìn cột `Cân` (`/office/sheets/1`)

- **Clicked:** Clicked `"Xem"` on the `T6 · 14/12/2026 · Ca 1 · Trang 1` row.
- **Screen showed (exact Vietnamese text):**
  - Heading & chips: `"Biểu mẫu 14/12/2026 · Ca 1 · Trang 1"`, `"Cần kiểm tra"`, `"1 ô cần kiểm tra"`
  - Tabs & toolbar: `"Các cuộn 20"`, `"Thông tin"`, `"Lịch sử 1"`, `"Ô cần kiểm tra tiếp 1/1"`
  - Table column header: `"Cân"` (column 2, right after `"#"`)
  - All 20 rows rendered on a single line with short labels:
    - Rows 1, 2, 4, 5, 7 (roll `06`), 8, 9, 10, 18: `"OK"` (green check circle)
    - Rows 3, 6 (roll `06`), 11: `"Lệch cân"` (orange half circle)
    - Rows 12, 13: `"KH chưa rõ"` (grey dashed circle; popover `"2 dòng KH khác nhau: dòng 16, 17"` / `"KHSX 12.26"`)
    - Row 14 (`ask` line): `"Chưa có KH"` (grey dashed circle; popover `"KHSX 12.26"`)
    - Row 15 (no plan line): `"Chưa có KH"` (grey dashed circle; no popover)
    - Row 16 (`net_kg = 69,5` flagged `doubt`): `"Thiếu số"` (orange dashed circle; popover `"Thiếu: Sau trừ bì"`)
    - Row 17 (`length_mm = 11` below `1000`): `"Thiếu số"` (orange dashed circle; popover `"Thiếu: Dài"`)
    - Row 19 (no photo): `"Thiếu số"` (orange dashed circle; popover `"Thiếu: ảnh rõ"`)
    - Row 20 (unchecked): `"—"` (grey empty circle; no popover)
  - Verified two rows sharing roll code `"06"` show independent results: row 6 is `"Lệch cân"` (`63 kg`), row 7 is `"OK"` (`69,8 kg`).
  - **Column layout measurements:**
    - `Cân` column width: **`108 px`** (down from `176 px` previously), single-line on every row with zero wrapping.
    - At `1440 px` (`540 px / 1956 px` table viewport): `#`, `Cân`, `Máy`, full `Khách hàng` (`160 px`), and `Loại màng` all fit in view without scrolling.
    - At `375 px` (`315 px / 1956 px` table viewport): `#`, `Cân` (`108 px`), `Máy`, and **`97 px` of `Khách hàng`** (`"Bao bì Minh Kh"`, `"Nhựa Hải Đăng"`, `"Đóng gói Việt T"`) fit in view (up from 2–3 letters before).
- **Screenshots:**
  - `evidence/weight-story-walk/02-step3-sheet-detail-1440.png` (rows 1–16)
  - `evidence/weight-story-walk/02b-step3-sheet-detail-bottom-1440.png` (rows 6–20)
  - `evidence/weight-story-walk/02-step3-sheet-detail-375.png` (rows 1–15)
  - `evidence/weight-story-walk/02b-step3-sheet-detail-bottom-375.png` (rows 6–20)

---

## Step 4 — Chị bấm vào một dòng lệch cân để xem số (popover)

- **Clicked:** Clicked (1440 px) / tapped (375 px) `"Lệch cân"` on row 3 (`Bao bì Minh Khang`, roll `03`, `net_kg = 40`).
- **Screen showed (exact Vietnamese text):**
  - Open `.wc__pop` popover (`140×100 px`, `in_viewport = true` at both 1440 px and 375 px):
    - `"Kế hoạch 49,7 kg"`
    - `"Thực tế 40 kg"`
    - `"Thiếu 9,7 kg"`
    - `"KHSX 12.26 · dòng 12"` (small grey source line; no tolerance sentence, no %, no check time)
  - Other popovers verified in DOM:
    - 2 agreeing lines `OK` (row 9): `"Kế hoạch 46,15 kg"` / `"Thực tế 46,2 kg"` / `"KHSX 12.26 · 2 dòng"`
    - 2 agreeing lines `Lệch cân` (row 11): `"Kế hoạch 46,15 kg"` / `"Thực tế 41 kg"` / `"Thiếu 5,15 kg"` / `"KHSX 12.26 · 2 dòng"`
    - Conflict (row 12): `"2 dòng KH khác nhau: dòng 16, 17"` / `"KHSX 12.26"`
    - Incomplete (rows 16, 17, 19): `"Thiếu: Sau trừ bì"`, `"Thiếu: Dài"`, `"Thiếu: ảnh rõ"`
- **Screenshots:**
  - `evidence/weight-story-walk/03-step4-popover-over-limit-1440.png`
  - `evidence/weight-story-walk/03-step4-popover-over-limit-375.png`

---

## Step 5 — Chị sửa số cân sai (`40` → `49,7`) và bấm `Lưu` (TRƯỚC khi worker chạy)

- **Clicked:** Replaced row 3 `Sau trừ bì` `"40"` with `"49,7"`, clicked `"Lưu"` (`POST /api/sheets/1/review`). Did **not** run worker drain yet.
- **Screen showed (exact Vietnamese text, BEFORE worker drain):**
  - Redirected to `/office/sheets/1?saved=1`; sheet status `"Đang kiểm tra"`; `"Lịch sử"` count `3`.
  - Toast banner: `"Đã lưu: 1 giá trị thay đổi. Biểu mẫu vẫn đang kiểm tra."`
  - Database queue (`weight_recheck`): `[1]`.
  - Row 3 `Sau trừ bì` input: `"49,7"`.
  - **All 20 `Cân` cells:** `"Đang kiểm…"` (neutral quarter-filled circle icon, `data-weight="pending"`, no popover button). Old `"Lệch cân"` and `"—"` are no longer shown while queued.
- **Screenshots:**
  - `evidence/weight-story-walk/04-step5-after-save-before-drain-1440.png`
  - `evidence/weight-story-walk/04-step5-after-save-before-drain-375.png`

---

## Step 6 — Worker chạy `drain` (có bảng alias) và cột `Cân` tự đổi không cần tải lại trang

- **Action:** Left the browser on `/office/sheets/1?saved=1`, placed an unsaved edit (`"49,65"`) and active focus in row 1's `Sau trừ bì` input, then ran `Loop.step()` (+15 s; `weight_runner.drain` with worker-only alias map `"Bao bì Minh Khang"` → `"Minh Khang"`). **Did NOT reload the page.**
- **Screen showed (exact Vietnamese text, AFTER drain via 5 s auto-refresh):**
  - Worker output: `Weight recheck: 2 written, 0 failed` (`unchanged = 18`, queue `[]`).
  - Within 5 s, `review.js` polled `GET /api/sheets/1/weights` and updated every `Cân` cell in place:
    - `no_reload = true`, unsaved value `"49,65"` preserved, input focus kept, scroll position unchanged (`scrollLeft = 1025` at 1440 px, `1137` at 375 px).
    - **Row 3 `Cân` cell:** turned from `"Đang kiểm…"` → **`"OK"`** by itself!
    - **Row 3 popover (opened directly on the swapped button):** `"Kế hoạch 49,7 kg"` / `"Thực tế 49,7 kg"` / `"KHSX 12.26 · dòng 12"`.
    - **Row 20 `Cân` cell:** turned from `"Đang kiểm…"` → **`"OK"`** (`"Kế hoạch 49,7 kg"` / `"Thực tế 49,8 kg"` / `"KHSX 12.26 · dòng 12"`).
- **Screenshots:**
  - `evidence/weight-story-walk/05-step6-after-drain-auto-1440.png`
  - `evidence/weight-story-walk/05-step6-after-drain-auto-375.png`

---

## Step 7 — Chị sửa tờ cũ (50 ngày trước) bằng Excel (`/office/sheets/2`)

- **Clicked:**
  1. Opened `/office/sheets/2` (`Biểu mẫu 25/10/2026 · Ca 2 · Trang 1`, `Đã kiểm tra`, 4 rolls of `Bao bì Phương Đông`, 50 days old).
  2. Downloaded Excel, edited row 1 `Sau trừ bì` `41` → `49.7`, uploaded via `"Thông tin"` → `"Sửa bằng Excel (cách cũ)"` (`POST /office/sheets/2/excel`).
  3. Captured screen right after redirect (before worker drain).
  4. Ran `Loop.step()` (+15 s; `drain` only, no 45-day limit) and waited for auto-refresh **without reload**.
- **Screen showed (exact Vietnamese text):**
  - **Before upload:** All 4 rows showed `"—"` (empty circle, no popover).
  - **Right after upload, BEFORE drain (`/office/sheets/2?corrected=1`):**
    - Toast: `"Đã lưu bản sửa: 1 giá trị thay đổi. Biểu mẫu chuyển sang Đã kiểm tra."`
    - Queue (`weight_recheck`): `[2]`.
    - **All 4 `Cân` cells immediately showed `"Đang kiểm…"`** (no popover).
  - **After drain (auto-refreshed without reload):**
    - Worker output: `Weight recheck: 4 written, 0 failed` (queue `[]`).
    - `no_reload = true`; cells swapped in place to `["OK", "OK", "OK", "Lệch cân"]`:
      - Row 1 (`49,7`): `"OK"` (`"Kế hoạch 49,7 kg"` / `"Thực tế 49,7 kg"` / `"KHSX 12.26 · dòng 19"`).
      - Row 2 (`49,6`): `"OK"`.
      - Row 3 (`49,8`): `"OK"`.
      - Row 4 (`39`): `"Lệch cân"` (`"Kế hoạch 49,7 kg"` / `"Thực tế 39 kg"` / `"Thiếu 10,7 kg"` / `"KHSX 12.26 · dòng 19"`).
- **Screenshots:**
  - `evidence/weight-story-walk/06-step7-old-sheet-before-excel-1440.png`
  - `evidence/weight-story-walk/06-step7-old-sheet-before-excel-375.png`
  - `evidence/weight-story-walk/07-step7-old-sheet-after-upload-before-drain-1440.png`
  - `evidence/weight-story-walk/07-step7-old-sheet-after-upload-before-drain-375.png`
  - `evidence/weight-story-walk/08-step7-old-sheet-after-drain-auto-1440.png`
  - `evidence/weight-story-walk/08-step7-old-sheet-after-drain-auto-375.png`

---

## Step 8 — Chị sửa KL/cuộn trên một dòng kế hoạch (R8) rồi quay lại Hồ sơ (`/office/plans/1` → `/office/sheets/1`)

- **Clicked:** Opened `/office/plans/1`, clicked `"Cần xem lại"` row 18 (`Công nghiệp Sao Bắc`), entered `"49,2"`, clicked `"Lưu xác nhận"`. Ran one normal worker pass (+15 s), inspected `/office/sheets/1`, then advanced clock +11 min (`_weight_sweep`) and reloaded `/office/sheets/1`.
- **Screen showed (exact Vietnamese text):**
  - **On `/office/plans/1?done=correct#line-...`:** Toast `"Đã lưu số đã sửa."`, row status `"Đã sửa: 49,2 kg"`.
  - **On `/office/sheets/1` BEFORE 10-min sweep:** Worker output `0 written, 0 unchanged` (queue `[]`). Row 14 still `"Chưa có KH"` (popover `"KHSX 12.26"`).
  - **On `/office/sheets/1` AFTER 11-min sweep + reload:** Worker output `Weight sweep: 1 written, 0 failed` (`unchanged = 19`). Row 14 updated to **`"OK"`** (popover `"Kế hoạch 49,2 kg"` / `"Thực tế 49,5 kg"` / `"KHSX 12.26 · dòng 18"`).
- **Screenshots:**
  - `evidence/weight-story-walk/09-step8-plan-edit-1440.png`
  - `evidence/weight-story-walk/09-step8-plan-edit-375.png`
  - `evidence/weight-story-walk/10-step8-hoso-before-sweep-1440.png`
  - `evidence/weight-story-walk/10-step8-hoso-before-sweep-375.png`
  - `evidence/weight-story-walk/11-step8-hoso-after-sweep-1440.png`
  - `evidence/weight-story-walk/11-step8-hoso-after-sweep-375.png`
