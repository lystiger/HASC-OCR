"""Library previews (static/img/forms/<slug>.webp) from the blank print pages: the sheet screenshots that
scripts/forms_evidence.js saves, each fitted on the card's 900x636 ground with even padding (never a photo).
    python scripts/forms_previews.py <sheet folder>"""
import sys
from pathlib import Path

from PIL import Image, ImageOps

OUT = Path(__file__).resolve().parent.parent / "hasc" / "web" / "static" / "img" / "forms"
W, H = 900, 636
GROUND = (231, 232, 234)  # the grey desk behind the paper on the print pages
PAD = 28


def preview(shot: Path) -> Image.Image:
    sheet = Image.open(shot).convert("RGB")
    if sheet.width >= sheet.height:  # landscape paper: as the existing preview, edge to edge
        return sheet.resize((W, H), Image.LANCZOS)
    canvas = Image.new("RGB", (W, H), GROUND)
    fitted = ImageOps.contain(sheet, (W - 2 * PAD, H - 2 * PAD), Image.LANCZOS)
    canvas.paste(fitted, ((W - fitted.width) // 2, (H - fitted.height) // 2))
    return canvas


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    for shot in sorted(folder.glob("*.png")):
        if shot.stem == "bao-cao-may-thoi":
            continue  # the HASC-A preview is the one already in the repository
        preview(shot).save(OUT / f"{shot.stem}.webp", quality=88, method=6)
        print(shot.stem)
