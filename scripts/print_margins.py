"""How far the ink of each page of a PDF is from the paper edges, in mm (needs pymupdf; not a project dependency).
    python scripts/print_margins.py evidence/v2.1.1/forms/*.pdf
Ink = every drawing, text block and image except a page-sized white background. Offices' printers cut 3 to 5 mm, so
the rule is 6 mm or more on every side."""
import sys

import pymupdf

MM = 25.4 / 72

for path in sys.argv[1:]:
    for number, page in enumerate(pymupdf.open(path), 1):
        paper = page.rect
        ink = pymupdf.Rect()
        for drawing in page.get_drawings():
            box = drawing["rect"]
            if box.width < paper.width * 0.98 or box.height < paper.height * 0.98:
                ink |= box
        for block in page.get_text("blocks"):
            ink |= pymupdf.Rect(block[:4])
        for image in page.get_image_info():
            ink |= pymupdf.Rect(image["bbox"])
        print(f"{path.rsplit('/', 1)[-1]} p{number} {paper.width * MM:.0f}x{paper.height * MM:.0f}: "
              f"left {ink.x0 * MM:.1f} top {ink.y0 * MM:.1f} right {(paper.x1 - ink.x1) * MM:.1f} bottom {(paper.y1 - ink.y1) * MM:.1f}")
