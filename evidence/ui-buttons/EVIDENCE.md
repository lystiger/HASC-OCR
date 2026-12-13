# Visual & Interaction Verification Evidence (`evidence/ui-buttons/`)

Baseline before-screenshots captured at `fa54653`; after-screenshots, focus proofs, and montages captured on the final branch state with `scripts/ui_seed.py` data only.

## Page-by-Page Visual Review (all 375 px, 1440 px, 1280×720, 1920×1080 images opened)

- `/office` (`office-375.png`, `office-1440.png`, `montage-office-1440.png`): Verified sole header Primary `Tải báo cáo ngày` (40 px, left label, right download icon, flat square), calendar icon buttons positioned cleanly inside 40 px date inputs, Tertiary `Lọc` aligned with 40 px selects, `Làm mới` as a Carbon link (not `.btn`), flat `Xem` row links on desktop and mobile (chip style removed), and 48 px dark topbar locked icon buttons.
- `/office/sheets/1` (`office_sheets_1-375.png`, `office_sheets_1-1440.png`): Verified flat square Tertiary `Tải tệp Excel` (download) and `Lưu` buttons at equal 40 px height on desktop and 2-col mobile grid, flat 32 px dark viewer toolbar controls, and Carbon underline tabs.
- `/office/sheets/2` (`office_sheets_2-375.png`, `office_sheets_2-1440.png`): Verified sole header Primary `#0F62FE` `Xác nhận` (replacing green `.btn--confirm`), Tertiary `Nhận kiểm tra` / `Tải tệp Excel` / `Lưu` (uniform label-only icon parity), Ghost `32px` `Ô cần kiểm tra tiếp 1/1` toolbar button, and equal-height single-line buttons on 375 px mobile.
- `/office/sheets/3` (`office_sheets_3-375.png`, `office_sheets_3-1440.png`): Verified same Carbon review header hierarchy (`Nhận kiểm tra`, `Tải tệp Excel`, `Lưu` Tertiary + `Xác nhận` Primary) and Ghost `Ô cần kiểm tra tiếp` on an `in_review` sheet.
- `/office/sheets/6` (`office_sheets_6-375.png`, `office_sheets_6-1440.png`): Verified failed-sheet header shows Tertiary `Nhận kiểm tra` and `Tải tệp Excel` cleanly aligned at 40 px with no shadow or radius.
- `/office/upload` (`office_upload-375.png`, `office_upload-1440.png`): Verified office-shell framing of the upload form: equal-width Tertiary 40 px `Chụp ảnh` and `Chọn ảnh có sẵn` buttons (stacked cleanly at 375 px), 48 px full-width Primary submit with left-aligned label, calendar icon inside date field, and `Làm mới` link.
- `/office/forms` (`office_forms-375.png`, `office_forms-1440.png`): Verified `Mở để in →` rendered as a Carbon link cue inside the clickable form card instead of a rounded `.btn` chip.
- `/office/plans` (`office_plans-375.png`, `office_plans-1440.png`, `office_plans-1280x720.png`, `office_plans-1920x1080.png`, `montage-office_plans-1440.png`): Verified Carbon File Uploader (`Tệp KHSX`, `Một tệp .xlsx, tối đa 20 MB`, dashed dropzone with Tertiary `Chọn tệp` + `chọn từ máy` link, disabled `#C6C6C6` / `#8D8D8D` Primary `Tải lên`), cleaned table columns (`Tệp | Nhận lúc | Giờ kế hoạch` with dotted tooltip `| Dòng` right-aligned `| Trạng thái` one-state-per-file `| actions`), Ghost `Thử lại` only on failed row before `Xem` link and borderless Ghost `⋯` overflow trigger, and `"N dòng"` spelled out on 375 px cards.
- `/office/plans/1` (`office_plans_1-375.png`, `office_plans_1-1440.png`): Verified header borderless Ghost `⋯` icon button beside Tertiary `Tác vụ ▾` menu button (label left, caret right), flat 40 px filter dropdowns, and square 32 px pagination controls.
- `/office/plans/4#line-41` (`office_plans_4-line-41-375.png`, `office_plans_4-line-41-1440.png`, `office_plans_4-line-41-1280x720.png`, `office_plans_4-line-41-1920x1080.png`, `montage-office_plans_4-line-41-1440.png`): Verified Tertiary `Tác vụ ▾` header menu button avoids competing with the side panel's Primary `Lưu xác nhận` (disabled `#C6C6C6` until a choice is selected), Carbon Secondary `#393939` `Hủy` paired left of Primary at equal width (16 px gap), wrapping cleanly on 1280×720 without truncation, and borderless Ghost `×` close icon button at top-right.
- `/ai` (`ai-375.png`, `ai-1440.png`): Verified sole Primary `Lưu ngân sách` in budget card, `In mã QR` as a Carbon link with printer icon, Primary `Lưu mã` in Zalo card, shared Carbon `file_uploader` for QR image (`Chọn ảnh QR` Tertiary + disabled `Lưu ảnh QR` Tertiary so card keeps one Primary), and Tertiary `Lọc` below full-width 375 px selects (no select option clipping).
- `/ai/zalo/qr-poster` (`ai_zalo_qr-poster-375.png`, `ai_zalo_qr-poster-1440.png`): Verified flat Carbon `← Quay lại trang AI` link and Primary `In mã QR (A4)` button (left label, right printer icon).
- `/admin/accounts` (`admin_accounts-375.png`, `admin_accounts-1440.png`, `montage-admin_accounts-1440.png`): Verified reset-request row `Đặt lại mật khẩu` changed from Primary to Ghost `32px`, sole Primary `Thêm tài khoản` in Add Account card, and borderless Ghost `⋯` overflow trigger on every manageable account row.
- `/admin/accounts/history` (`admin_accounts_history-375.png`, `admin_accounts_history-1440.png`): Verified Carbon underline tabs and dark shell icon buttons intact with zero regressions.
- `/account` (`account-375.png`, `account-1440.png`): Verified Tertiary `Yêu cầu đặt lại mật khẩu`, one Primary per form card (`Lưu tên mới`, `Lưu mật khẩu mới`), and 32 px password eye icon buttons aligned inside all three password inputs.
- `/change-password` (`change-password-375.png`, `change-password-1440.png`): Verified 48 px full-width left-aligned Primary `Lưu mật khẩu mới` and aligned password eye icon buttons.
- `/operator` (`operator-375.png`, `operator-1440.png`, `montage-operator-1440.png`): Verified two equal-width Tertiary 40 px photo picker buttons (`Chụp ảnh`, `Chọn ảnh có sẵn`) with left-aligned labels, 48 px full-width Primary submit button, calendar icon inside date box, and `Làm mới` link.
- `/login` (`login-375.png`, `login-1440.png`): Verified 48 px full-width left-aligned Primary `Đăng nhập`, aligned password eye icon button, and `Quên mật khẩu?` link.
- `/forgot-password` (`forgot-password-375.png`, `forgot-password-1440.png`): Verified 48 px full-width left-aligned Primary `Gửi yêu cầu` and `Quay lại đăng nhập` link.

## Keyboard & Focus Ring Pass

- `focus-plans-1440.png`: Confirmed Carbon 2 px `#0F62FE` inset focus ring visible on `Chọn tệp` picker; 22 Tab stops on `/office/plans`, 0 without focus ring, 0 without accessible name.
- `focus-plan-panel-1440.png`: Confirmed Carbon 2 px `#0F62FE` inset focus ring AND styled dark `Đóng` tooltip visible on the side panel `×` icon button; 35 Tab stops on `/office/plans/4#line-41`, 0 without focus ring, 0 without accessible name.
- `/office`: 25 Tab stops, 0 without focus ring, 0 without accessible name.
- `/operator`: 10 Tab stops, 0 without focus ring, 0 without accessible name.

## Automated `scripts/ui_check.js`

- `43 page checks, 0 problems` (all 375/1440/1280/1920 checks + border-radius=0 + box-shadow=none at rest + icon-only accessible names + <=1 primary per area + navigation-as-links + KHSX uploader disabled-on-load / invalid `.txt` error / `×` remove / valid `.xlsx` enable / inline `.is-loading` & single-POST duplicate-submit prevention).
