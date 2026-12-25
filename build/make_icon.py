"""assets/app.ico üretir (zarf simgesi, 16-256 px). Pillow gerekir. build.bat tarafından çağrılır."""
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "assets" / "app.ico"
BRAND = (15, 108, 189)       # kurumsal mavi
S = 512                      # büyük çizip küçültüyoruz: kenarlar yumuşak olur


def draw() -> Image.Image:
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((16, 16, S - 16, S - 16), radius=110, fill=BRAND)
    # zarf gövdesi
    l, t, r, b = 96, 150, S - 96, S - 150
    d.rounded_rectangle((l, t, r, b), radius=26, fill=(255, 255, 255))
    # kapak çizgileri
    w = 26
    d.line((l + 18, t + 18, S // 2, t + 140, r - 18, t + 18), fill=BRAND, width=w, joint="curve")
    return img


def main():
    OUT.parent.mkdir(parents=True, exist_ok=True)
    big = draw()
    sizes = [(16, 16), (20, 20), (24, 24), (32, 32), (40, 40), (48, 48), (64, 64), (128, 128), (256, 256)]
    big.resize((256, 256), Image.LANCZOS).save(OUT, sizes=sizes)
    print(f"Simge yazıldı: {OUT}")


if __name__ == "__main__":
    main()
