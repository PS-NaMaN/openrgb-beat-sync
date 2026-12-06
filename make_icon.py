"""Generates icon.ico / icon.png: a colour-wheel ring with equaliser bars in the middle."""
import colorsys, os
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))


def render(size=256):
    S = size * 4                                     # supersample for smooth edges
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    pad = S * 0.03
    steps = 180
    for i in range(steps):                           # rainbow ring
        r, g, b = (int(255 * c) for c in colorsys.hsv_to_rgb(i / steps, 1, 1))
        a0 = i * 360 / steps - 90
        d.pieslice([pad, pad, S - pad, S - pad], a0, a0 + 360 / steps + 0.6, fill=(r, g, b, 255))
    inner = S * 0.17
    d.ellipse([inner, inner, S - inner, S - inner], fill=(22, 24, 29, 255))
    # equaliser bars
    heights = [0.34, 0.58, 0.82, 0.58, 0.34]
    bw, gap = S * 0.075, S * 0.035
    total = len(heights) * bw + (len(heights) - 1) * gap
    x = (S - total) / 2
    cy = S / 2
    for h in heights:
        hh = S * 0.42 * h
        d.rounded_rectangle([x, cy - hh / 2, x + bw, cy + hh / 2], radius=bw / 2, fill=(255, 255, 255, 255))
        x += bw + gap
    return img.resize((size, size), Image.LANCZOS)


def ensure_icon():
    ico = os.path.join(HERE, "icon.ico")
    if not os.path.exists(ico):
        big = render(256)
        big.save(ico, sizes=[(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)])
        big.save(os.path.join(HERE, "icon.png"))
    return ico


if __name__ == "__main__":
    for f in ("icon.ico", "icon.png"):
        p = os.path.join(HERE, f)
        if os.path.exists(p):
            os.remove(p)
    print(ensure_icon())
