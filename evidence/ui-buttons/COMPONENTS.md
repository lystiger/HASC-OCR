# HASC Carbon Interaction System — Component Specification

Implementation: `hasc/web/templates/_buttons.html`, `hasc/web/templates/_icons.html`, `hasc/web/static/css/app.css`, `hasc/web/static/js/ui.js`.
Theme: IBM Carbon Design System (White theme tokens), flat square geometry (`border-radius: 0`, `box-shadow: none` at rest), IBM Plex Sans `14px / 400` (`body-compact-01`, `line-height: 1.28572`).

---

## 1. Semantic Color Tokens (`:root` in `app.css`)

| Token | Value | Carbon Role |
| --- | --- | --- |
| `--cds-button-primary` | `#0F62FE` | Primary container (Blue 60) |
| `--cds-button-primary-hover` | `#0050E6` | Primary hover |
| `--cds-button-primary-active` | `#002D9C` | Primary active (Blue 80) |
| `--cds-button-secondary` | `#393939` | Secondary container (Gray 80) |
| `--cds-button-secondary-hover` | `#474747` | Secondary hover |
| `--cds-button-secondary-active` | `#6F6F6F` | Secondary active (Gray 60) |
| `--cds-button-tertiary` | `#0F62FE` | Tertiary border & label |
| `--cds-button-tertiary-hover` | `#0050E6` | Tertiary hover fill |
| `--cds-button-tertiary-active` | `#002D9C` | Tertiary active fill |
| `--cds-button-danger-primary` | `#DA1E28` | Danger primary fill (Red 60) |
| `--cds-button-danger-secondary` | `#DA1E28` | Danger tertiary/ghost label & border |
| `--cds-button-danger-hover` | `#B81921` | Danger hover fill |
| `--cds-button-danger-active` | `#750E13` | Danger active fill (Red 80) |
| `--cds-button-disabled` | `#C6C6C6` | Disabled contained fill / tertiary border (Gray 30) |
| `--cds-text-on-color` | `#FFFFFF` | Label/icon on filled containers |
| `--cds-text-on-color-disabled` | `#8D8D8D` | Label/icon on disabled containers (Gray 50) |
| `--cds-text-disabled` | `#8D8D8D` | Label/icon for disabled tertiary/ghost |
| `--cds-link-primary` | `#0F62FE` | Link & ghost button label |
| `--cds-link-primary-hover` | `#0043CE` | Link & ghost hover label (Blue 70) |
| `--cds-link-primary-active` | `#161616` | Link active label |
| `--cds-background-hover` | `#E8E8E8` | Ghost & icon-button hover background |
| `--cds-background-active` | `#C6C6C6` | Ghost & icon-button active background |
| `--cds-focus` | `#0F62FE` | Focus ring (light surfaces) |
| `--cds-focus-inset` | `#FFFFFF` | 1 px inner contrast inset on filled buttons |
| `--cds-focus-inverse` | `#FFFFFF` | Focus ring (dark topbar & sidebar) |
| `--cds-icon-primary` | `#161616` | Light-surface icon button color |
| `--cds-icon-on-color` | `#FFFFFF` | Dark-surface icon button color |
| `--cds-icon-disabled` | `#8D8D8D` | Disabled icon color |
| `--cds-tooltip-bg` / `--cds-tooltip-text` | `#161616` / `#FFFFFF` | Icon-button hover/focus tooltip |

---

## 2. Sizing & Spacing

| Size Class | Height | Vertical Padding | Horizontal Padding (no icon) | Horizontal Padding (with 16 px icon) | Context |
| --- | --- | --- | --- | --- | --- |
| `btn--sm` | `32px` (`2rem`) | `5px` | `16px` left / `64px` right (Ghost: `16px` / `16px`) | `16px` left / `16px` right, `32px` gap (Ghost: `8px` gap) | Table rows, dense toolbars |
| `btn--md` (default) | `40px` (`2.5rem`) | `9px` | `16px` left / `64px` right (Ghost: `16px` / `16px`) | `16px` left / `16px` right, `32px` gap (Ghost: `8px` gap) | Standard forms & headers (matches 40 px inputs) |
| `btn--lg` | `48px` (`3rem`) | `13px` | `16px` left / `64px` right | `16px` left / `16px` right, `32px` gap | Large productive CTAs (login, operator submit) |

- Labels are **left-aligned** (`justify-content: space-between; text-align: left`), wrap instead of truncating (`white-space: normal`), and use sentence case.
- Icons are `16px`, right-aligned after the label, inheriting `currentColor`.
- Button groups (`.btn-group`, `.line-panel__foot`, `.zalo-join-actions`) use `16px` (`--space-5`) gap and equal column widths (`grid-auto-columns: minmax(0, 1fr)`).

---

## 3. Variants & States

### Button Variants (`button(...)` macro)

| Variant | Class | When to Use | Rest (bg / border / fg) | Hover | Active | Disabled |
| --- | --- | --- | --- | --- | --- | --- |
| Primary | `.btn--primary` | Sole main action per page header, card, or panel | `--cds-button-primary` / transparent / `#FFF` | `--cds-button-primary-hover` | `--cds-button-primary-active` | `--cds-button-disabled` / `--cds-button-disabled` / `--cds-text-on-color-disabled` |
| Secondary | `.btn--secondary` | Negative half of a pair (`Hủy` left of Primary; `Tắt mã` paired with `Lưu mã`). Never alone. | `--cds-button-secondary` / transparent / `#FFF` | `--cds-button-secondary-hover` | `--cds-button-secondary-active` | `--cds-button-disabled` / `--cds-button-disabled` / `--cds-text-on-color-disabled` |
| Tertiary | `.btn--tertiary` | Independent lower-emphasis actions, filter submits, file pickers (`Chọn tệp`), secondary menu buttons | `transparent` / `--cds-button-tertiary` / `--cds-button-tertiary` | `--cds-button-tertiary-hover` / same / `#FFF` | `--cds-button-tertiary-active` / same / `#FFF` | `transparent` / `--cds-button-disabled` / `--cds-text-disabled` |
| Ghost | `.btn--ghost` | Low-emphasis contextual actions (row `Thử lại`, `Ô cần kiểm tra tiếp`, `Đặt lại mật khẩu` in table) | `transparent` / transparent / `--cds-link-primary` | `--cds-background-hover` / transparent / `--cds-link-primary-hover` | `--cds-background-active` / transparent / `--cds-link-primary-hover` | `transparent` / transparent / `--cds-text-disabled` |
| Danger Primary | `.btn--danger` | Primary destructive confirmation | `--cds-button-danger-primary` / transparent / `#FFF` | `--cds-button-danger-hover` | `--cds-button-danger-active` | `--cds-button-disabled` / `--cds-button-disabled` / `--cds-text-on-color-disabled` |
| Danger Tertiary | `.btn--danger-tertiary` | Standalone destructive action | `transparent` / `--cds-button-danger-secondary` / `--cds-button-danger-secondary` | `--cds-button-danger-hover` / same / `#FFF` | `--cds-button-danger-active` / same / `#FFF` | `transparent` / `--cds-button-disabled` / `--cds-text-disabled` |
| Danger Ghost | `.btn--danger-ghost` | Low-emphasis contextual destructive row action (`Gỡ quyền`) | `transparent` / transparent / `--cds-button-danger-secondary` | `--cds-button-danger-hover` / transparent / `#FFF` | `--cds-button-danger-active` / transparent / `#FFF` | `transparent` / transparent / `--cds-text-disabled` |

- **Focus-visible**: Filled buttons (`primary`, `secondary`, `danger`) render a 2 px `#0F62FE` inset ring (`1px` border + `1px` inset shadow) plus `1px` `#FFFFFF` inner inset shadow. Unfilled buttons (`tertiary`, `ghost`) render a 2 px `#0F62FE` inset border.
- **Loading (`.is-loading`)**: `ui.js` / `review.js` locks the form against duplicate submit (`data-submitting="1"`), disables the submit button, sets `aria-busy="true"`, hides any trailing icon, and displays a 16 px inline CSS spinner on the right.

### Macro Signature

```jinja
{% from "_buttons.html" import button, link_button, icon_button, overflow_menu, menu_button, file_uploader %}

{{ button("Lưu ngân sách", variant="primary", size="md", type="submit") }}
{{ link_button("Tải tệp Excel", "/office/sheets/1/excel", variant="tertiary", size="md", icon_name="download", download=True) }}
```

---

## 4. Navigation Links (`.cds-link`, `.table-link`)

- Used for all navigation (`Xem`, `Làm mới`, `Xoá bộ lọc`, `In mã QR`, `Quay lại đăng nhập`, `Mở để in` card cue).
- Color `--cds-link-primary` (`#0F62FE`), hover `--cds-link-primary-hover` (`#0043CE`) + underline, focus-visible `2px solid #0F62FE` inset outline.
- `link_button()` is restricted strictly to file downloads (`a[download]`) or the sole primary CTA on a dead-end state (`/logout` → `Đăng nhập lại`).

---

## 5. IconButton (`icon_button(...)` macro)

- Square borderless ghost button: `48px` (`icon-btn--lg`) in top bar, `40px` (`icon-btn--md`) in headers/panels/sidebar rail, `32px` (`icon-btn--sm`) in tables, inputs, and file items.
- Two surface tones: `icon-btn--light` (`#161616` icon, `#E8E8E8` hover, `#0F62FE` inset focus) and `icon-btn--dark` (`#FFFFFF` icon, `#353535` hover, `#FFFFFF` inset focus).
- Accessibility: mandatory `aria-label`, plus CSS hover & `focus-visible` tooltip via `data-tooltip`, `data-tooltip-pos` (`top|bottom|left|right`), and `data-tooltip-align` (`center|start|end` to avoid viewport edge clipping). Locked top-bar buttons carry `aria-disabled="true"` and `"<Tên> · sắp có"` tooltips.

---

## 6. Overflow Menu & Menu Button (`overflow_menu(...)`, `menu_button(...)`)

- Native `<details class="row-menu cds-menu">` progressive enhancement (works without JS; `ui.js` closes on outside click or `Escape` and returns focus to `<summary>`).
- **Overflow Menu**: borderless ghost `icon-btn` trigger (`⋯` 16 px SVG, `32px` in tables, `40px` in page headers). Opens a flat square panel (`role="menu"`) with `.menu-item` buttons/links matching the trigger height (`32px`/`40px`). Destructive items (`Gỡ`, `Vô hiệu hóa`, `Xóa tài khoản`) use `.menu-item--danger` (`#DA1E28` rest, `#B81921` fill + `#FFFFFF` text on hover).
- **Menu Button** (`Tác vụ ▾` on `/office/plans/{id}`): `.btn--tertiary.btn--md.btn--has-icon` with left-aligned label and right-aligned 16 px chevron that rotates when open. Chosen as **Tertiary** (per Carbon Menu Button guidelines) because file-level management (`Gỡ`/`Khôi phục`/`Thử lại`) is secondary to line verification and avoids competing with the side panel's Primary `Lưu xác nhận`.

---

## 7. File Uploader (`file_uploader(...)` macro)

- Anatomy: single-line heading (`Tệp KHSX`), constraints description (`Một tệp .xlsx, tối đa {{ max_mb }} MB`), dashed drag-and-drop zone (`.file-pick--drop`) containing a **Tertiary** `40px` `Chọn tệp` button plus an inline text link trigger (`chọn từ máy`), vertical file item list (`.cds-uploader__list`), and a **Primary** `40px` `Tải lên` submit button (or Tertiary when inside a card that already owns a Primary button, e.g. `/ai` QR upload).
- Chosen file item (`.cds-file-item`): `40px` height matching inputs, truncated filename (`text-overflow: ellipsis`) with full filename `title` tooltip, `32px` Ghost `icon-btn` `×` (`aria-label="Bỏ tệp <name>"`, styled tooltip `Bỏ tệp`).
- Client-side validation (`ui.js`): checks `data-extensions`, `data-max-mb`, and non-empty size on selection/drop. Invalid files render `.cds-file-item--error` with a red status icon and `role="alert"` message directly below the item while keeping `Tải lên` disabled. Server-side validation remains unchanged.
- Submit guard: `Tải lên` is `disabled` on initial render, enables only when a valid file is selected, locks with `.is-loading` and `disabled` while submitting (blocking duplicate POSTs), and restores cleanly on browser `pageshow`.
- Keyboard: `Space`/`Enter` on `Chọn tệp` or `chọn từ máy` opens picker; `Tab` reaches `×`; `Space`/`Enter` on `×` removes the item and returns focus to the file picker.
