"""Biểu mẫu in: the blank paper forms the office prints, one card each on /office/forms.

To add a form: put its print page in templates/forms/<slug>.html (sheets with their own @page rule and print
button), a preview image in static/img/forms/<slug>.webp made from that blank page (*.png is git-ignored), and one
entry in FORMS below. A form with `href` has no print page of its own: its card opens that address.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from hasc.web.errors import AppError
from hasc.zalo.replies import receipt_text
from hasc.web.roles import ROLE_PERMISSIONS, require_role

router = APIRouter()

PAGE_ROLES = frozenset(ROLE_PERMISSIONS["review_sheet"])

# status: dang_dung | sap_dung | mau_cu. origin: hasc (designed here) | rebuilt (from photos) | original (the office's file).
# version: the paper's own "Lần" or revision, or "—". roles: who sees the card (default: whoever may open the page).
FORMS: list[dict] = [
    {
        "slug": "bao-cao-may-thoi",
        "title": "Báo cáo chi tiết máy thổi",
        "code": "HASC-A",
        "version": "rev 3",
        "summary": "Mặt trước dòng 1–25, mặt sau dòng 26–50.",
        "paper": "A4 ngang · in 2 mặt",
        "status": "dang_dung",
        "origin": "hasc",
    },
    {
        "slug": "bao-cao-san-xuat-ngay",
        "title": "Báo cáo sản xuất ngày",
        "code": "HASC281224",
        "version": "—",
        "summary": "Hai ca trên một tờ: máy T1, T6, T2, T3, M1, M2, M3.",
        "paper": "A4 dọc · 1 mặt",
        "status": "dang_dung",
        "origin": "rebuilt",
    },
    {
        "slug": "thong-tin-hat-dau-vao",
        "title": "Thông tin hạt đầu vào",
        "code": "",
        "version": "—",
        "summary": "Mã hạt, số lần pha, trộn đầu và máy trộn, hai bảng trên một tờ.",
        "paper": "A4 dọc · 1 mặt",
        "status": "dang_dung",
        "origin": "rebuilt",
    },
    {
        "slug": "gui-anh-zalo",
        "title": "Gửi ảnh qua Zalo",
        "code": "",
        "version": "—",
        "summary": "Thẻ bốn bước cho người ở xưởng gửi ảnh biểu mẫu qua Zalo.",
        "paper": "A4 dọc · 1 tờ",
        "status": "dang_dung",
        "origin": "hasc",
    },
    {
        "slug": "zalo-qr-poster",
        "href": "/ai/zalo/qr-poster",
        "title": "Mã QR kết bạn bot Zalo",
        "code": "",
        "version": "—",
        "summary": "Áp phích mã QR và mã tham gia để dán ở xưởng.",
        "paper": "A4 dọc · 1 tờ",
        "status": "dang_dung",
        "origin": "hasc",
        "roles": frozenset({"admin"}),
    },
    {
        "slug": "bao-cao-may-thoi-cu",
        "title": "Báo cáo chi tiết máy thổi T1, T6, T2, T3",
        "code": "BMMT01-2022/HASC",
        "version": "Lần 02",
        "summary": "Mẫu cũ: mặt trước chi tiết cuộn, mặt sau Màng ống và Báo cáo xén hàng.",
        "paper": "A4 ngang · in 2 mặt",
        "status": "mau_cu",
        "origin": "rebuilt",
    },
]

# Heading order on the page; a group with no card for the viewer is not shown.
GROUPS = (("dang_dung", "Đang dùng"), ("sap_dung", "Sắp dùng"), ("mau_cu", "Mẫu cũ"))
STATUS_ICONS = {"dang_dung": "check", "sap_dung": "empty", "mau_cu": "dashed"}
STATUS_TONES = {"dang_dung": "success", "sap_dung": "neutral", "mau_cu": "neutral"}
STATUS_LABELS = dict(GROUPS)

_BY_SLUG = {form["slug"]: form for form in FORMS}


def visible_to(form: dict, role: str) -> bool:
    return role in form.get("roles", PAGE_ROLES)


def form_groups(role: str) -> list[dict]:
    """The cards this role may see, under their headings in page order; empty groups are left out."""
    groups = []
    for status, heading in GROUPS:
        cards = [f | {"href": f.get("href") or f"/office/forms/{f['slug']}"}
                 for f in FORMS if f["status"] == status and visible_to(f, role)]
        if cards:
            groups.append({"status": status, "heading": heading, "forms": cards})
    return groups


@router.get("/office/forms", response_class=HTMLResponse)
def forms_page(
    request: Request,
    user: dict = Depends(require_role("review_sheet")),
):
    return request.app.state.templates.TemplateResponse(
        request=request,
        name="forms.html",
        context={"user": user, "groups": form_groups(user["role"]), "STATUS_ICONS": STATUS_ICONS,
                 "STATUS_TONES": STATUS_TONES},
    )


@router.get("/office/forms/{slug}", response_class=HTMLResponse)
def form_print_page(
    slug: str,
    request: Request,
    user: dict = Depends(require_role("review_sheet")),
):
    form = _BY_SLUG.get(slug)
    if form is None or form.get("href") or not visible_to(form, user["role"]):
        raise AppError(code="not_found", message="Không có biểu mẫu này", status_code=404)
    return request.app.state.templates.TemplateResponse(
        request=request, name=f"forms/{slug}.html", context={"receipt": receipt_text(1)}  # the card quotes the bot's words
    )
