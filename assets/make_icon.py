"""Generate the application icon (used by build.ps1). Run: python assets/make_icon.py"""
import os

from PIL import Image, ImageDraw

SIZE = 256
BG = (18, 26, 38, 255)        # panel dark
ARROW = (81, 214, 106, 255)   # coach green
OUTLINE = (10, 15, 22, 255)


def draw(size):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    r = int(size * 0.22)
    d.rounded_rectangle([0, 0, size - 1, size - 1], radius=r, fill=BG)

    # diagonal arrow, bottom-left -> top-right
    pad = int(size * 0.20)
    start = (pad, size - pad)
    end = (size - pad, pad)
    width = max(4, int(size * 0.085))
    d.line([start, end], fill=OUTLINE, width=width + max(3, width // 3))
    d.line([start, end], fill=ARROW, width=width)

    # arrow head
    head = int(size * 0.30)
    wing = int(size * 0.20)
    d.polygon([end,
               (end[0] - head, end[1] + wing * 0.15),
               (end[0] - wing * 0.15, end[1] + head)],
              fill=OUTLINE)
    inner = int(size * 0.24)
    iwing = int(size * 0.15)
    d.polygon([(end[0] - int(size * 0.02), end[1] + int(size * 0.02)),
               (end[0] - inner + int(size * 0.02), end[1] + int(size * 0.03)),
               (end[0] - int(size * 0.02), end[1] + inner - int(size * 0.02))],
              fill=ARROW)
    return img


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    large = draw(SIZE)
    large.save(os.path.join(here, "coach.ico"),
               sizes=[(16, 16), (24, 24), (32, 32), (48, 48),
                      (64, 64), (128, 128), (256, 256)])
    large.save(os.path.join(here, "coach.png"))
    print("wrote", os.path.join(here, "coach.ico"))
