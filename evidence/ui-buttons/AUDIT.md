# HASC Frontend Button & Interactive Component Audit

Baseline commit: `fa54653` (`feat/ui-carbon`).
Rules: IBM Carbon Design System (White theme tokens; button, file-uploader, and menu-buttons guidelines) and `LysOmarchy/design/carbon-interaction.md`.

## Summary of Systemic Problems Found

1. **Chip button recipe (`--btn-chip-*`)**: Every `.btn`, `.btn--secondary`, `.btn--danger`, `.btn--confirm`, `.row-menu > summary`, and mobile `.table-link` uses `border-radius: 8px` and 4-layer drop/inset shadows (`--btn-chip-shadow`). Carbon buttons are flat and square (`border-radius: 0`, `box-shadow: none`).
2. **Variant misuse**: `.btn--secondary` (white chip) is used for standalone actions, file pickers, filter submit, navigation links (`Xem`, `Làm mới`, `Xoá bộ lọc`, `In mã QR`, `Quay lại đăng nhập`), and row actions. In Carbon, Secondary (`#393939`) is strictly the negative half of a paired action (`Hủy` beside Primary), Tertiary (`#0F62FE` outline) is for independent secondary actions and file pickers, Ghost (`#0F62FE` text, transparent bg) is for low-emphasis contextual actions, and Links (`<a>`) are for navigation.
3. **Multiple / misplaced Primary actions**:
   - `/office/plans` uses a Primary blue button for row-level `Thử lại` on failed rows (must be Ghost).
   - `/admin/accounts` uses a Primary blue button for row-level `Đặt lại mật khẩu` inside the reset-requests table (must be Ghost).
   - `/ai` uses a Primary blue button for row-level `Khôi phục` in the Zalo senders table (must be Ghost).
   - `/office/sheets/{id}` uses a custom green `.btn--confirm` instead of Carbon Primary (`#0F62FE`).
   - `/office/plans/{id}` uses a Primary `Tác vụ ▾` menu button in the header while the side panel holds the screen's Primary `Lưu xác nhận` (making `Tác vụ ▾` Tertiary avoids competing primaries and matches Carbon's menu-button guidance for secondary file-management actions).
4. **Disabled & loading states**: `.btn:disabled` uses `opacity: 0.45` instead of Carbon's `#C6C6C6` container / `#8D8D8D` text tokens. Buttons lack an inline loading state and double-submit prevention on the button itself.
5. **Alignment & padding**: `.btn` centers labels (`justify-content: center`) instead of Carbon left-aligned labels with right-aligned 16 px icons.
6. **File uploader**: `/office/plans` uses a `.file-pick--drop` box with a `.btn--secondary` label and an enabled-on-load Primary `Tải lên` button, no file item chip with remove `×`, no client-side extension/size validation before submit, and no duplicate-submit guard.
7. **Icon buttons**: Top-bar `.topbar-action`, sidebar `.sidebar-collapse`, panel `.icon-btn`, table `.row-menu > summary`, password `.password-toggle`, date `.date-field__btn`, and toast `.toast__close` each use separate ad-hoc CSS, lack styled hover/focus tooltips (relying on native `title` or none), and mix sizes/radii/shadows.
8. **Page-specific button overrides in `app.css`**: `.btn--confirm`, `.plan-table .plan-actions .btn`, `.plan-upload > .btn`, `.zalo-print-btn`, `.zalo-join-actions .btn`, `.review-head__actions .btn`, `.review-tools__next .btn`, `.correction-form__row .btn`, `.filter-form__actions .btn`, `.line-panel__foot .btn`, `.row-menu.menu--primary > summary`, `.row-menu__panel .btn`, mobile `.sheet-table .c-action .table-link`, and `.poster-bar__btn` override heights, padding, radii, or shadows per page.

---

## Page-by-Page Inventory & Target Mapping

### Shared Shell (`base.html`, `office_base.html`)

| Page / Area | Element | Current Class / Look | Behavior | Target Variant / Component | Reason |
| --- | --- | --- | --- | --- | --- |
| `base.html` header | `Tài khoản`, `Đăng xuất` | `.site-nav a` | Navigate to `/account`, `/logout` | Keep shell header nav links (Carbon dark header links, `border-radius: 0`) | Navigation links in dark UI shell |
| `office_base.html` topbar | Mobile `Menu` trigger | `label.menu-toggle-btn` | Toggles `#menu-toggle` drawer on `<=900px` | Standardize to Carbon dark shell icon trigger (`48px` height, `0` radius) | Consistent dark shell hit area |
| `office_base.html` topbar | `Tìm kiếm`, `Thông báo`, `Trợ giúp`, `Ứng dụng` | `button.topbar-action` (`aria-disabled="true"`, `title` only) | Planned locked actions | Shared `icon_button` (`size="lg"` `48px`, `tone="dark"`, `aria-disabled="true"`, styled hover/focus tooltip `… · sắp có`) | Requirement 11: one icon-button component, `48px` in topbar, styled tooltip |
| `office_base.html` sidebar | Nav items (`Hồ sơ` … `Tài khoản của tôi`) | `a.office-nav__item` | Page navigation | Keep shell sidebar links (already `border-radius: 0`, tooltip on collapsed rail) | Navigation |
| `office_base.html` sidebar foot | `Thu gọn` | `button.sidebar-collapse` (`title` + collapsed tooltip) | Collapse/expand desktop sidebar | Shared icon-button tooltip + focus styling (`40px` rail hit area / full-width expanded row, dynamic `aria-label` & tooltip) | Requirement 11: consistent icon button & tooltip |
| `office_base.html` sidebar foot | User menu `minh ▾` | `details.user-menu > summary` + links | Opens `/account` & `/logout` | Keep shell user menu, `border-radius: 0`, Carbon focus ring | Shell navigation menu |

### `/office` — Quản lý biểu mẫu sản xuất (`office.html`, `office_sheets_partial.html`)

| Element | Current Class / Look | Behavior | Target Variant / Component | Reason |
| --- | --- | --- | --- | --- |
| `Tải báo cáo ngày` | `button.btn` (rounded shadowed blue) | Submits GET `/office/report` download | `button(..., variant="primary", size="md", icon="download")` | Sole Primary action in page header |
| 4 summary tiles | `a.office-tile` | Navigate to filtered `/office?...` | Keep as Carbon selectable filter tiles (navigation links, not buttons) | Navigation / filter links |
| `Lọc` | `button.btn.btn--secondary` (white chip) | Submits filter GET form | `button(..., variant="tertiary", size="md")` | Independent action paired with 40 px inputs; page already has a Primary |
| `Làm mới` | `a.btn.btn--secondary` (white chip) | Navigates/reloads current `/office` URL | Carbon action link (`a.cds-link.cds-link--md`) | Navigation = link, never `.btn` |
| `Xoá bộ lọc` | `a.btn.btn--secondary.office-clear-filter` | Navigates to `/office` | Carbon action link (`a.cds-link.cds-link--md`) | Navigation = link, never `.btn` |
| Table row `Xem` | `a.table-link` (desktop link; mobile chip button!) | Navigates to `/office/sheets/{id}` | `a.table-link` on desktop AND mobile (flat link/row target, remove mobile chip shadow & radius) | Navigation = link; eliminate chip recipe |

### `/office/sheets/{id}` — Chi tiết & kiểm tra biểu mẫu (`office_detail.html`)

| Element | Current Class / Look | Behavior | Target Variant / Component | Reason |
| --- | --- | --- | --- | --- |
| `← Quay lại danh sách biểu mẫu` | `a.back-link` | Navigates to `/office` | Carbon link (`a.back-link`, `border-radius: 0`) | Navigation |
| `Nhận kiểm tra` / `Tiếp quản kiểm tra` | `button.btn.btn--secondary` | POST `/pickup` | `button(..., variant="tertiary", size="md")` | Independent header action |
| `Tải tệp Excel` | `a.btn.btn--secondary[download]` | Downloads Excel file | `link_button(..., variant="tertiary", size="md", icon="download", download=True)` | File download trigger (not page navigation) |
| `Lưu` | `button.btn.btn--secondary[data-review-save]` | Saves edits via fetch without confirming | `button(..., variant="tertiary", size="md")` | Independent header action |
| `Xác nhận` | `button.btn.btn--confirm` (custom green chip) | Saves & confirms sheet | `button(..., variant="primary", size="md")` | Sole Primary action in header; removes non-Carbon `.btn--confirm` |
| Photo viewer toolbar (`Ảnh N`, `−`, `+`, `Vừa khung`, `Xoay`) | `button.viewer__btn` (rounded dark) | Switch photo, zoom, fit, rotate | Flat square dark-toolbar ghost/icon controls (`border-radius: 0`, `32px` height, tooltips on `−`/`+`/`Xoay`) | Remove radius; consistent `32px` toolbar height |
| Tabs (`Các cuộn`, `Thông tin`, `Lịch sử`) | `button[role="tab"]` | Switch review panel tabs | Keep Carbon underline tabs (`border-radius: 0`, Carbon focus ring) | Standard Carbon tabs |
| `Ô cần kiểm tra tiếp N/N F8` | `button.btn.btn--small.btn--secondary` | Jumps to next flagged cell | `button(..., variant="ghost", size="sm")` | Contextual toolbar action, `32px` dense height |
| `Tải ảnh gốc`, `Xem các lượt gọi AI...` | Plain `<a>` | Download photo / navigate to `/ai` | Keep as Carbon inline links | Navigation / inline download |
| `Lưu ngày / ca / tờ` (Info tab) | `button.btn.btn--secondary` | POST `/move` | `button(..., variant="tertiary", size="md")` | Independent form action inside Info tab |
| Correction Excel upload (Info tab) | `.file-pick` + `label.btn.btn--secondary` + `button.btn.btn--secondary` `Tải lên bản sửa` | Uploads corrected `.xlsx` | Shared `file_uploader` macro (`picker_variant="tertiary"`, `submit_variant="primary"`, disabled until valid `.xlsx`, remove `×`, client-side `.xlsx` check, no double submit) | Requirement 7–9 & shared uploader reuse; sole Primary inside `#panel-info` |

### `/office/plans` — Kế hoạch (`plans.html`)

| Element | Current Class / Look | Behavior | Target Variant / Component | Reason |
| --- | --- | --- | --- | --- |
| KHSX file uploader | `.file-pick--drop` + `label.btn.btn--secondary` `Chọn tệp KHSX` + `button.btn` `Tải lên` (enabled on load) | Upload `.xlsx` plan file | Shared `file_uploader` macro: heading `Tệp KHSX`, description `Một tệp .xlsx, tối đa {{ max_mb }} MB`, drag-and-drop zone with trigger link + **Tertiary** `Chọn tệp` button, chosen file item (ellipsis + tooltip, `×` remove button, inline error under item for invalid extension/size), **Primary** `Tải lên` button **disabled until valid file selected** with inline loading & duplicate-submit lock | Requirements 7–9, Carbon File Uploader spec |
| Table row filename link | `a.cell-name__title` | Navigates to `/office/plans/{id}` | Keep as link (`border-radius: 0`) | Navigation |
| Table row `Xem` | `a.btn.btn--secondary.btn--small` (white chip!) | Navigates to `/office/plans/{id}` | `a.table-link` | Navigation = link, placed next to `⋯` |
| Table row `Thử lại` (failed rows only) | `button.btn.btn--small` (Primary blue chip!) | POST `/retry` | `button(..., variant="ghost", size="sm")` | Contextual row action = Ghost, never Primary; placed before `Xem` |
| Table row `⋯` overflow menu | `details.row-menu > summary` (rounded shadowed chip) | Opens `Gỡ` / `Khôi phục` menu | Shared `overflow_menu` macro: borderless Ghost `icon_button` (`size="sm"` `32px`, `⋯` SVG, `aria-label="Thao tác"`, styled tooltip); menu items flat (`40px` or `32px` matching trigger), `Gỡ` styled as `.menu-item--danger` | Requirement 10 & Carbon Overflow Menu spec |

### `/office/plans/{id}` — Chi tiết kế hoạch (`plan_detail.html`)

| Element | Current Class / Look | Behavior | Target Variant / Component | Reason |
| --- | --- | --- | --- | --- |
| Breadcrumb (`Home`, `Kế hoạch`) | `a` | Navigate home / list | Keep as Carbon breadcrumb links | Navigation |
| Header `⋯` menu | `details.row-menu.menu--ghost > summary` (rounded shadowed chip!) | Opens `Danh sách kế hoạch` link | Shared `overflow_menu` macro (`size="md"` `40px`, borderless Ghost icon button, `aria-label="Thêm"`, styled tooltip) | Header overflow = Ghost icon button |
| Header `Tác vụ ▾` menu button | `details.row-menu.menu--primary > summary.btn` (rounded shadowed blue chip) | Opens `Thử lại` / `Gỡ` / `Khôi phục` | Shared `menu_button` macro (**Tertiary** `size="md"` `40px`, label left + chevron right, `Gỡ` styled `.menu-item--danger`) | Carbon menu-buttons guideline: file actions are secondary to line verification, and avoids competing with side-panel Primary `Lưu xác nhận` |
| Page tabs (`Xem & xác minh`, `Tổng quan`) | `button[role="tab"]` | Switch tabs | Carbon underline tabs (`0` radius, Carbon focus ring) | Standard Carbon tabs |
| Filter dropdowns (`Trạng thái`, `Số dòng mỗi trang`) | `details.dd > summary.dd__button` + `button.dd__option` | Client-side filter & page size | Flat Carbon dropdown trigger (`border-radius: 0`, `40px` height) & listbox options | Consistent Carbon flat controls |
| Pager buttons (`<`, `1..N`, `>`) | `button.pager__btn` (generated by `plan.js`) | Switch table page | Flat square `32px`/`40px` Ghost-style buttons (`border-radius: 0`, tooltips on prev/next) | Remove radius; Carbon focus ring |
| Line row link | `a.row-link` | Opens line side panel (`#line-{id}`) | Keep as link | Navigation / disclosure |
| Side panel `×` close | `a.icon-btn.line-panel__close` | Closes side panel | Shared `icon_button` (`size="md"` `40px`, Ghost borderless, `aria-label="Đóng"`, styled tooltip `Đóng`) | Requirement 11: unified icon button |
| Side panel tabs (`Thông tin`, `Công thức`) | `button[role="tab"]` | Switch panes | Carbon underline tabs (`0` radius) | Standard Carbon tabs |
| No-JS choice submits (`Giữ số in`, `Dùng số tính`, `Lưu số sửa`) | `button.btn.btn--small.btn--secondary.choice__submit` | Fallback form submits without JS | `button(..., variant="tertiary", size="sm", classes="choice__submit")` | Independent fallback actions |
| Side panel footer `Hủy` | `button.btn.btn--secondary[data-close]` | Closes panel | `button(..., variant="secondary", size="md")` | Carbon Secondary (`#393939`) paired left of Primary in panel footer |
| Side panel footer `Lưu xác nhận` | `button.btn[data-save][disabled]` | Submits selected radio form | `button(..., variant="primary", size="md", disabled=True)` | Sole Primary in panel, bottom-right, equal width to `Hủy`, Carbon disabled tokens |

### `/operator` & `/office/upload` — Tải lên biểu mẫu sản xuất (`operator.html`)

| Element | Current Class / Look | Behavior | Target Variant / Component | Reason |
| --- | --- | --- | --- | --- |
| `Ảnh 1 · mặt trước`: `Chụp ảnh`, `Chọn ảnh có sẵn` | `label.btn.btn--secondary.btn--small.file-pick__option` | Open camera / photo gallery | Shared `file_uploader` photo-picker mode: two **Tertiary** `size="md"` (`40px`) equal-width buttons (`16px` gap, labels left-aligned) + chosen file item with `×` remove button | Prompt explicitly specifies two Tertiary buttons, labels left, matching 40 px inputs |
| `Ảnh 2 · mặt sau`: `Chụp ảnh`, `Chọn ảnh có sẵn` | `label.btn.btn--secondary.btn--small.file-pick__option` | Open camera / photo gallery | Same shared photo-picker component (two **Tertiary** `size="md"` equal-width buttons + file item with `×`) | Consistency with Ảnh 1 |
| `Gửi: T1 · Ca 2 · ...` | `button#submit-btn.btn` (rounded shadowed, inline `width: 100%; font-size: 1.05rem`) | Submits upload form | `button(..., variant="primary", size="lg", classes="btn--full")` (`48px` large productive, label left) | Sole Primary action in upload form card; removes inline style |
| `Làm mới` (Biểu mẫu đã gửi card) | `a.btn.btn--secondary.btn--small` | Navigates to `/` (refreshes list) | Carbon action link (`a.cds-link.cds-link--sm`) | Navigation = link, never `.btn` |

### `/office/forms` & `/office/forms/bao-cao-may-thoi` (`forms.html`, `forms/bao-cao-may-thoi.html`)

| Element | Current Class / Look | Behavior | Target Variant / Component | Reason |
| --- | --- | --- | --- | --- |
| Form card `Mở để in` (`forms.html`) | `span.btn.btn--small.form-card__action` inside `<a class="form-card">` | Entire card navigates to `/office/forms/{slug}` | Carbon link cue (`span.cds-link.form-card__action` with right arrow/chevron, NOT `.btn`) | Card is navigation, never fake `.btn` |
| `← Biểu mẫu in` (`bao-cao-may-thoi.html`) | `a.back` | Navigates to `/office/forms` | Carbon link color `#0F62FE` | Navigation |
| `In biểu mẫu` (`bao-cao-may-thoi.html`) | `button.print` (`border-radius: 6px`, `#111`) | Calls `window.print()` | Carbon Primary flat square button (`#0F62FE`, `border-radius: 0`, `40px`, left-aligned) | Consistent flat Carbon primary action on print chrome |

### `/ai`, `/ai/calls/{id}`, `/ai/zalo/qr-poster` (`ai.html`, `ai_calls_partial.html`, `ai_zalo_partial.html`, `ai_call.html`, `zalo_qr_poster.html`)

| Element | Current Class / Look | Behavior | Target Variant / Component | Reason |
| --- | --- | --- | --- | --- |
| `Lưu ngân sách` | `button.btn` | POST `/ai/settings` | `button(..., variant="primary", size="md")` | Sole Primary in Budget card |
| `In mã QR` | `a.btn.btn--secondary.btn--small.zalo-print-btn` | Navigates to `/ai/zalo/qr-poster` (`target="_blank"`) | Carbon link (`a.cds-link.cds-link--sm` with trailing printer icon) | Navigation = link, never `.btn` |
| `Lưu mã` | `button.btn[name="action"][value="save"]` | POST `/ai/zalo/join-code` | `button(..., variant="primary", size="md")` | Sole Primary in Zalo admin card |
| `Tắt mã` | `button.btn.btn--secondary[name="action"][value="clear"]` | POST `/ai/zalo/join-code` clear | `button(..., variant="secondary", size="md")` | Paired negative half next to Primary `Lưu mã` |
| QR image upload (`Chọn ảnh QR` + `Lưu ảnh QR` / `Đổi ảnh QR`) | `.file-pick` + `label.btn.btn--secondary.btn--small` + `button.btn.btn--small.btn--secondary` | POST `/ai/zalo/qr-image` | Shared `file_uploader` macro (`picker_variant="tertiary"`, `submit_variant="tertiary"` so card keeps 1 Primary, `size="md"`, disabled until valid image chosen, client-side type & 5 MB check, remove `×`, no double submit) | Shared uploader reuse while preserving 1 Primary per card |
| Senders table `Gỡ quyền` | `button.btn.btn--small.btn--secondary` | POST `/revoke` | `button(..., variant="danger-ghost", size="sm")` | Contextual destructive row action = Danger Ghost |
| Senders table `Khôi phục` | `button.btn.btn--small` (Primary!) | POST `/restore` | `button(..., variant="ghost", size="sm")` | Contextual row action = Ghost, never Primary |
| `Lọc` (AI calls filter) | `button.btn.btn--secondary` | GET `/ai#ai-calls` | `button(..., variant="tertiary", size="md")` | Independent filter action matching `40px` selects |
| AI calls `Chi tiết`, `Bỏ lọc`, `Xem ảnh` | Plain `<a>` | Navigation | Keep as Carbon links | Navigation |
| Zalo inbox `Thử tải lại` | `button.btn.btn--small.btn--secondary` | POST `/ai/zalo/{id}/retry` | `button(..., variant="ghost", size="sm")` | Contextual row action = Ghost |
| `ai_call.html` `← Quay lại trang AI`, `Biểu mẫu #N` | `a.back-link`, `a` | Navigation | Keep as Carbon links | Navigation |
| `zalo_qr_poster.html` `← Quay lại trang AI` | `a.poster-bar__back` (rounded) | Navigation | Carbon link (`border-radius: 0`) | Navigation |
| `zalo_qr_poster.html` `In mã QR (A4)` | `button.btn.poster-bar__btn` | `window.print()` | `button(..., variant="primary", size="md", icon="printer")` | Sole Primary action in poster bar, label left + icon right |

### `/admin/accounts` & `/admin/accounts/history` (`admin_accounts.html`, `admin_accounts_table.html`, `admin_accounts_history.html`)

| Element | Current Class / Look | Behavior | Target Variant / Component | Reason |
| --- | --- | --- | --- | --- |
| Tabs (`Danh sách tài khoản`, `Lịch sử thao tác`) | `.tabs a` | Navigation | Keep as Carbon underline tab links | Navigation |
| Reset-requests table `Đặt lại mật khẩu` | `button.btn.btn--small` (Primary!) | POST `action=reset` | `button(..., variant="ghost", size="sm")` | Contextual row action = Ghost, avoids multiple primaries in one card |
| `Thêm tài khoản` | `button.btn` | POST/htmx `action=add` | `button(..., variant="primary", size="md")` | Sole Primary in Add Account card |
| Accounts table `⋯` menu | `details.row-menu > summary` (rounded shadowed chip) | Opens role & account actions | Shared `overflow_menu` macro (`size="sm"` `32px`, borderless Ghost icon button, `aria-label="Thao tác"`, styled tooltip) | Requirement 10: borderless overflow trigger |
| Inside accounts menu: `Đổi vai trò` | `button.btn.btn--secondary` | POST/htmx `action=role` | `button(..., variant="tertiary", size="sm")` beside `32px` select | Paired action inside menu panel |
| Inside accounts menu: `Đặt lại mật khẩu`, `Đăng xuất mọi phiên`, `Kích hoạt lại` | `button.btn.btn--secondary` | POST/htmx | Flat Carbon menu items (`.menu-item`) | Consistent menu styling across app |
| Inside accounts menu: `Vô hiệu hóa`, `Xóa tài khoản` | `button.btn.btn--danger` (red chip) | POST/htmx | Flat Carbon danger menu items (`.menu-item.menu-item--danger`) | Consistent danger menu items (like `Gỡ`) |

### `/account`, `/login`, `/forgot-password`, `/change-password`, `/logout`

| Page | Element | Current Class / Look | Behavior | Target Variant / Component | Reason |
| --- | --- | --- | --- | --- | --- |
| `/account` | `Yêu cầu đặt lại mật khẩu` | `button.btn.btn--secondary` | POST `/account/reset-request` | `button(..., variant="tertiary", size="md")` | Independent action in card |
| `/account` | `Lưu tên mới` | `button.btn` | POST `/account/username` | `button(..., variant="primary", size="md")` | Sole Primary in card |
| `/account` | `Lưu mật khẩu mới` | `button.btn` | POST `/account/password` | `button(..., variant="primary", size="md")` | Sole Primary in card |
| `/login` | `Đăng nhập` | `button.btn` (`width: 100%`) | POST `/login` | `button(..., variant="primary", size="lg", classes="btn--full")` | Sole Primary CTA |
| `/login` | `Quên mật khẩu?` | `a` | Navigates to `/forgot-password` | Carbon link | Navigation |
| `/forgot-password` | `Gửi yêu cầu` | `button.btn` (`width: 100%`) | POST `/forgot-password` | `button(..., variant="primary", size="lg", classes="btn--full")` | Sole Primary CTA |
| `/forgot-password` | `Quay lại đăng nhập` (after submit) | `a.btn.btn--secondary` (`width: 100%`) | Navigates to `/login` | Carbon link (`a.cds-link`) | Navigation = link, never `.btn` |
| `/change-password` | `Lưu mật khẩu mới` | `button.btn` (`width: 100%`) | POST `/change-password` | `button(..., variant="primary", size="lg", classes="btn--full")` | Sole Primary CTA |
| `/logout` | `Đăng nhập lại` | `a.btn` | Navigates to `/login` | `link_button(..., variant="primary", size="md")` | Explicit primary CTA exception on dead-end logged-out card (flagged & reported by `ui_check`) |

### Dynamic JS-Created Controls (`ui.js`, `plan.js`)

| Script | Element | Current Look | Target |
| --- | --- | --- | --- |
| `ui.js` | `.password-toggle` (eye icon inside password inputs) | `44px`, `border-radius: 2px`, no tooltip | Shared `.icon-btn.icon-btn--sm` (`32px` inside `40px` field, `0` radius, styled tooltip `Hiện mật khẩu` / `Ẩn mật khẩu`, Carbon focus ring) |
| `ui.js` | `.date-field__btn` (calendar icon inside date inputs) | `40px`, `border-radius: 2px`, no tooltip | Shared `.icon-btn.icon-btn--sm` (`32px` inside `40px` field, `0` radius, styled tooltip `Mở lịch chọn ngày`, Carbon focus ring) |
| `ui.js` | `.toast__close` (`×` on toasts) | Plain button, `×` text, no tooltip | Shared `.icon-btn.icon-btn--sm` (`32px`, `0` radius, `aria-label="Đóng"`, styled tooltip) |
| `plan.js` | `.pager__btn` (table pagination) | `40px`, `border-radius: 2px`, no tooltips | Flat square `32px` (`border-radius: 0`, Carbon focus ring, `data-tooltip` on prev/next) |
