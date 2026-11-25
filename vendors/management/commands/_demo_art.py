"""Locally generated flat illustrations for the demo content (Pillow only, no photo assets).

Every function returns ``bytes`` ready for ``ImageField.save``. Sizes: products 800x800 JPEG on an ivory
ground, banners / hero 1600x600 JPEG, icons and logos 256x256 PNG.
"""

from __future__ import annotations

import colorsys
import io
import textwrap

from PIL import Image, ImageDraw, ImageFont

NAVY, TEAL, GOLD, IVORY = (10, 59, 88), (11, 127, 134), (233, 177, 60), (251, 248, 241)
_FONT_DIRS = ("C:/Windows/Fonts/", "/usr/share/fonts/truetype/dejavu/")


def _font(size: int, bold: bool = False) -> ImageFont.ImageFont:
    for folder in _FONT_DIRS:
        for name in (("segoeuib.ttf", "DejaVuSans-Bold.ttf") if bold else ("segoeui.ttf", "DejaVuSans.ttf")):
            try:
                return ImageFont.truetype(folder + name, size)
            except OSError:
                continue
    return ImageFont.load_default(size)


def _tint(seed: str, s: float = 0.45, v: float = 0.78) -> tuple[int, int, int]:
    """A stable pleasant colour per name, so a product's gallery images share one palette."""
    h = (sum(ord(c) * (i + 3) for i, c in enumerate(seed)) % 360) / 360
    return tuple(int(c * 255) for c in colorsys.hsv_to_rgb(h, s, v))


def _mix(a, b, t: float):
    return tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3))


def _gradient(size: tuple[int, int], top, bottom, diagonal: bool = True) -> Image.Image:
    w, h = size
    small = Image.new("RGB", (64, 64))
    px = small.load()
    for y in range(64):
        for x in range(64):
            t = (x + y) / 126 if diagonal else y / 63
            px[x, y] = _mix(top, bottom, t)
    return small.resize(size, Image.BILINEAR)


def _jpeg(img: Image.Image, quality: int = 82) -> bytes:
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=quality, optimize=True)
    return buf.getvalue()


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG", optimize=True)
    return buf.getvalue()


def _rounded_mask(size: tuple[int, int], radius: int) -> Image.Image:
    scale = 3
    mask = Image.new("L", (size[0] * scale, size[1] * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, size[0] * scale - 1, size[1] * scale - 1), radius * scale, fill=255)
    return mask.resize(size, Image.LANCZOS)


# ---- glyphs: a simple geometric "product" per category family, drawn on a 400x400 box centred at (cx, cy)
def _glyph(d: ImageDraw.ImageDraw, kind: str, cx: int, cy: int, fg, accent) -> None:
    def box(x0, y0, x1, y1):
        return (cx + x0, cy + y0, cx + x1, cy + y1)

    if kind == "fashion":
        d.polygon([(cx - 70, cy - 120), (cx - 30, cy - 135), (cx, cy - 105), (cx + 30, cy - 135), (cx + 70, cy - 120),
                   (cx + 150, cy - 50), (cx + 110, cy - 10), (cx + 80, cy - 40), (cx + 80, cy + 130), (cx - 80, cy + 130),
                   (cx - 80, cy - 40), (cx - 110, cy - 10), (cx - 150, cy - 50)], fill=fg)
        d.ellipse(box(-30, -125, 30, -85), fill=accent)
    elif kind == "electronics":
        d.rounded_rectangle(box(-80, -140, 80, 140), 28, fill=fg)
        d.rounded_rectangle(box(-64, -118, 64, 112), 14, fill=accent)
        d.ellipse(box(-12, 118, 12, 134), fill=accent)
    elif kind == "home":
        d.ellipse(box(-90, -30, 90, 140), fill=fg)
        d.rounded_rectangle(box(-36, -120, 36, -20), 12, fill=fg)
        d.rounded_rectangle(box(-52, -140, 52, -112), 10, fill=accent)
        d.ellipse(box(-40, 20, 40, 100), fill=accent)
    elif kind == "beauty":
        d.rounded_rectangle(box(-62, -30, 62, 140), 22, fill=fg)
        d.rounded_rectangle(box(-26, -90, 26, -30), 8, fill=accent)
        d.rounded_rectangle(box(-40, -130, 40, -90), 10, fill=fg)
        d.rounded_rectangle(box(-36, 20, 36, 90), 12, fill=accent)
    elif kind == "groceries":
        d.rounded_rectangle(box(-85, -70, 85, 140), 30, fill=fg)
        d.rounded_rectangle(box(-95, -120, 95, -64), 14, fill=accent)
        d.rounded_rectangle(box(-60, 0, 60, 80), 16, fill=accent)
    elif kind == "kids":
        d.rectangle(box(-120, 20, -20, 120), fill=fg)
        d.rectangle(box(0, 20, 100, 120), fill=accent)
        d.rectangle(box(-70, -80, 30, 20), fill=accent)
        d.polygon([(cx + 60, cy - 90), (cx + 140, cy + 20), (cx - 20, cy + 20)], fill=fg)
    elif kind == "sports":
        d.rounded_rectangle(box(-150, -16, 150, 16), 8, fill=fg)
        for x0, x1 in ((-150, -105), (105, 150)):
            d.rounded_rectangle(box(x0, -80, x1, 80), 14, fill=accent)
        for x0, x1 in ((-105, -80), (80, 105)):
            d.rounded_rectangle(box(x0, -56, x1, 56), 10, fill=fg)
    else:  # automotive: a wheel
        d.ellipse(box(-130, -130, 130, 130), fill=fg)
        d.ellipse(box(-82, -82, 82, 82), fill=accent)
        d.ellipse(box(-26, -26, 26, 26), fill=fg)
        for dx, dy in ((0, -60), (0, 60), (-60, 0), (60, 0)):
            d.ellipse(box(dx - 10, dy - 10, dx + 10, dy + 10), fill=fg)


def _wrap(text: str, width: int) -> str:
    return "\n".join(textwrap.wrap(text, width=width)[:3])


def product_image(name: str, kind: str, index: int = 0) -> bytes:
    """800x800 JPEG: ivory ground, a rounded tinted tile, a geometric glyph and the product name."""
    base = _tint(name)
    top, bottom = _mix(base, (255, 255, 255), 0.55), _mix(base, (255, 255, 255), 0.15)
    fg = _mix(base, NAVY, 0.55 - 0.1 * (index % 3))
    accent = _mix(base, (255, 255, 255), 0.75)
    img = Image.new("RGB", (800, 800), IVORY)
    tile = _gradient((620, 620), top, bottom, diagonal=index % 2 == 0)
    img.paste(tile, (90, 90), _rounded_mask((620, 620), 72))
    d = ImageDraw.Draw(img, "RGBA")
    if index % 3 == 1:  # second shot: a large initial instead of the glyph
        d.text((400, 330), name[0].upper(), font=_font(300, True), fill=fg + (235,), anchor="mm")
    elif index % 3 == 2:  # third shot: glyph, bigger accent disc
        d.ellipse((230, 150, 570, 490), fill=accent + (200,))
        _glyph(d, kind, 400, 320, fg, GOLD)
    else:
        d.ellipse((250, 170, 550, 470), fill=accent + (170,))
        _glyph(d, kind, 400, 320, fg, accent)
    d.text((400, 585), _wrap(name, 22), font=_font(34, True), fill=NAVY + (255,), anchor="mm", align="center")
    d.rounded_rectangle((350, 645, 450, 653), 4, fill=GOLD + (255,))
    return _jpeg(img)


def banner_image(seed: str, size: tuple[int, int] = (1600, 600)) -> bytes:
    """Wide banner / hero JPEG in the brand palette: soft shapes only, because the page overlays its own headline."""
    base = _tint(seed, 0.5, 0.55)
    img = _gradient(size, _mix(NAVY, base, 0.45), _mix(TEAL, base, 0.25))
    ov = Image.new("RGBA", size, (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    w, h = size
    d.ellipse((w * 0.58, -h * 0.35, w * 1.15, h * 0.9), fill=GOLD + (60,))
    d.ellipse((w * 0.72, h * 0.25, w * 1.05, h * 1.2), fill=(255, 255, 255, 36))
    d.ellipse((-w * 0.08, h * 0.7, w * 0.22, h * 1.4), fill=GOLD + (46,))
    d.ellipse((w * 0.30, h * 0.55, w * 0.50, h * 0.95), fill=(255, 255, 255, 22))
    return _jpeg(Image.alpha_composite(img.convert("RGBA"), ov), 80)


def icon_image(label: str, kind: str) -> bytes:
    """256x256 transparent PNG tile: a tinted disc with the category glyph."""
    base = _tint(label, 0.4, 0.85)
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.ellipse((8, 8, 248, 248), fill=_mix(base, (255, 255, 255), 0.35) + (255,))
    glyph = Image.new("RGBA", (800, 800), (0, 0, 0, 0))
    _glyph(ImageDraw.Draw(glyph), kind, 400, 400, _mix(base, NAVY, 0.7), (255, 255, 255, 255))
    glyph = glyph.crop((200, 200, 600, 600)).resize((150, 150), Image.LANCZOS)
    img.alpha_composite(glyph, (53, 53))
    return _png(img)


def logo_image(name: str) -> bytes:
    """256x256 PNG store logo: rounded gradient square with the store's initials."""
    base = _tint(name, 0.5, 0.5)
    tile = _gradient((256, 256), _mix(NAVY, base, 0.3), _mix(TEAL, base, 0.3))
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    img.paste(tile, (0, 0), _rounded_mask((256, 256), 56))
    d = ImageDraw.Draw(img)
    initials = "".join(w[0] for w in name.split()[:2]).upper()
    d.text((128, 118), initials, font=_font(104, True), fill=IVORY + (255,), anchor="mm")
    d.rounded_rectangle((98, 182, 158, 190), 4, fill=GOLD + (255,))
    return _png(img)
