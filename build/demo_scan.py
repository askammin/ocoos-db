"""Create a synthetic image-only two-page PDF for OCR smoke tests."""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
import reportlab


def create(path):
    font = ImageFont.truetype(str(Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"), 64)
    pages = []
    for labels in ((("Ada Martin", "17"), ("Marta Lopez", "29")), (("Elena Rossi", "38"),)):
        page = Image.new("RGB", (1400, 800), "white")
        ink = ImageDraw.Draw(page)
        for row, (name, value) in enumerate((("Name", "Units"), *labels)):
            y = 105 + 157 * row
            ink.text((85, y), name, font=font, fill="black")
            ink.text((800, y), value, font=font, fill="black")
        pages.append(page)
    try:
        pages[0].save(path, format="PDF", resolution=160, save_all=True, append_images=pages[1:])
    finally:
        for page in pages:
            page.close()


if __name__ == "__main__":
    create(Path(sys.argv[1]))
