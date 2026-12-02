"""Biểu mẫu in: the blank paper forms the office prints, one card each on /office/forms.

To add a form: put its print page in templates/forms/<slug>.html (A4 sheets with its own
@page rule and print button), a preview image in static/img/forms/<slug>.webp (*.png is git-ignored), and one entry
in FORMS below.
"""

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse

from hasc.web.errors import AppError
from hasc.web.roles import require_role

router = APIRouter()

FORMS: list[dict] = [
    {
        "slug": "bao-cao-may-thoi",
        "title": "Báo cáo chi tiết máy thổi",
        "code": "HASC-A",
        "summary": "Mặt trước dòng 1–25, mặt sau dòng 26–50.",
        "paper": "A4 ngang · in 2 mặt",
    },
]

_BY_SLUG = {form["slug"]: form for form in FORMS}


@router.get("/office/forms", response_class=HTMLResponse)
def forms_page(
    request: Request,
    user: dict = Depends(require_role("review_sheet")),
):
    return request.app.state.templates.TemplateResponse(
        request=request, name="forms.html", context={"user": user, "forms": FORMS}
    )


@router.get("/office/forms/{slug}", response_class=HTMLResponse)
def form_print_page(
    slug: str,
    request: Request,
    user: dict = Depends(require_role("review_sheet")),
):
    if slug not in _BY_SLUG:
        raise AppError(code="not_found", message="Không có biểu mẫu này", status_code=404)
    return request.app.state.templates.TemplateResponse(request=request, name=f"forms/{slug}.html", context={})
