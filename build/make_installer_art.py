"""Kurulum sihirbazı görsellerini üretir (build\\installer\\*.bmp). Pillow gerekir. build.bat setup çağırır.

Inno Setup "modern" sihirbaz: sol panel 164x314, sağ üst simge 55x55 (100 %). Yüksek DPI ekranlarda
bulanık görünmemesi için 150 % ve 200 % boyutları da üretilir; Inno ekrana en uygun olanı seçer.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "build" / "installer"
LOGO = ROOT / "assets" / "company_logo.png"
BRAND = (15, 108, 189)
BRAND_DARK = (8, 62, 118)
FONTS = Path("C:/Windows/Fonts")
SCALES = (100, 150, 200)


def _font(bold: bool, size: int):
    for name in (("segoeuib.ttf", "arialbd.ttf") if bold else ("segoeui.ttf", "arial.ttf")):
        try:
            return ImageFont.truetype(str(FONTS / name), size)
        except OSError:
            continue
    return ImageFont.load_default()


def _envelope(d: ImageDraw.ImageDraw, cx: int, cy: int, w: int, color, bg):
    h = int(w * 0.66)
    l, t, r, b = cx - w // 2, cy - h // 2, cx + w // 2, cy + h // 2
    d.rounded_rectangle((l, t, r, b), radius=max(2, w // 14), fill=color)
    lw = max(2, w // 11)
    d.line((l + lw, t + lw, cx, t + int(h * 0.55), r - lw, t + lw), fill=bg, width=lw, joint="curve")


def side_panel(scale: int) -> Image.Image:
    k = scale / 100
    W, H = round(164 * k), round(314 * k)
    img = Image.new("RGB", (W, H), BRAND)
    px = img.load()
    for y in range(H):                      # dikey geçiş: üstte marka mavisi, altta koyu
        t = y / (H - 1)
        c = tuple(round(BRAND[i] + (BRAND_DARK[i] - BRAND[i]) * t) for i in range(3))
        for x in range(W):
            px[x, y] = c
    d = ImageDraw.Draw(img)
    # büyük, silik dekoratif daire
    r = round(120 * k)
    d.ellipse((W - r, H * 0.42 - r, W + r, H * 0.42 + r), outline=(52, 132, 210), width=max(1, round(k)))
    # şirket logosu (beyaz) üstte
    if LOGO.exists():
        logo = Image.open(LOGO).convert("RGBA")
        lw = round(124 * k)
        logo = logo.resize((lw, round(logo.height * lw / logo.width)), Image.LANCZOS)
        img.paste(logo, ((W - lw) // 2, round(30 * k)), logo)
    # zarf simgesi
    box = round(64 * k)
    cy = round(H * 0.42)
    d.rounded_rectangle(((W - box) // 2, cy - box // 2, (W + box) // 2, cy + box // 2),
                        radius=round(14 * k), fill=(255, 255, 255))
    _envelope(d, W // 2, cy, round(40 * k), BRAND, (255, 255, 255))
    # ürün adı ve açıklama
    f1, f2, f3 = _font(True, round(17 * k)), _font(False, round(10 * k)), _font(False, round(8.5 * k))
    y = round(H * 0.62)
    for text, font, fill, gap in (("Kurumsal Posta", f1, (255, 255, 255), 26),
                                  ("Kurumsal e-posta istemcisi", f2, (214, 232, 250), 0)):
        tw = d.textlength(text, font=font)
        d.text(((W - tw) / 2, y), text, font=font, fill=fill)
        y += round(gap * k)
    foot = "© 2026 Kurumsal Posta"
    tw = d.textlength(foot, font=f3)
    d.text(((W - tw) / 2, H - round(24 * k)), foot, font=f3, fill=(170, 200, 230))
    return img


def small_icon(scale: int) -> Image.Image:
    n = round(55 * scale / 100)
    img = Image.new("RGB", (n, n), (255, 255, 255))
    d = ImageDraw.Draw(img)
    pad = round(n * 0.06)
    d.rounded_rectangle((pad, pad, n - pad, n - pad), radius=round(n * 0.2), fill=BRAND)
    _envelope(d, n // 2, n // 2, round(n * 0.56), (255, 255, 255), BRAND)
    return img


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    for s in SCALES:
        side_panel(s).save(OUT / f"wizard_{s}.bmp")
        small_icon(s).save(OUT / f"wizard_small_{s}.bmp")
    print(f"Sihirbaz görselleri yazıldı: {OUT}")


if __name__ == "__main__":
    main()
