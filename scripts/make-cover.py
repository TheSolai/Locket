#!/usr/bin/env python3
"""Make the Locket cover and thumbnail.

Two images:

    docs/cover.png      1200x630   the social card, the Gumroad cover
    docs/thumbnail.png  1200x1200  the square Gumroad thumbnail

The artwork is the app itself: a real screenshot of the shipped Locket, with
the wordmark and the price over it. No illustration, no mock-up — this is
what the thing looks like on your Mac.

Run it with any Python that has Pillow:

    python3 scripts/make-cover.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
except ImportError:  # pragma: no cover
    print("this needs Pillow: pip install pillow", file=sys.stderr)
    raise SystemExit(1)

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs"
SHOTS = Path("/tmp/hh/locket-shots")

PRICE = "£25"

# Deep plum, brass, cream.
PLUM_DEEP = (14, 9, 17)
BRASS = (198, 158, 96)
CREAM = (242, 234, 224)

MONO = [
    "/System/Library/Fonts/SFNSMono.ttf",
    "/System/Library/Fonts/Menlo.ttc",
    "/System/Library/Fonts/Supplemental/PTMono.ttc",
]
SANS = [
    "/System/Library/Fonts/HelveticaNeue.ttc",
    "/System/Library/Fonts/Helvetica.ttc",
    "/System/Library/Fonts/Supplemental/Arial.ttf",
]


def font(paths: list[str], size: int) -> ImageFont.FreeTypeFont:
    for p in paths:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except OSError:
                continue
    return ImageFont.load_default()


def tracked(draw: ImageDraw.ImageDraw, xy: tuple[int, int], text: str,
            f: ImageFont.FreeTypeFont, fill: tuple[int, int, int],
            spacing: float) -> int:
    x, y = xy
    for ch in text:
        draw.text((x, y), ch, font=f, fill=fill)
        x += draw.textlength(ch, font=f) + spacing
    return x - xy[0] - spacing


def shot(name: str) -> Image.Image:
    """The real screenshot, used as the artwork."""
    for candidate in (SHOTS / name, ROOT / "site" / "media" / name):
        if candidate.exists():
            return Image.open(candidate).convert("RGB")
    raise SystemExit(f"missing screenshot: {name}")


def cover_crop(img: Image.Image, width: int, height: int, anchor_x: float = 0.0,
               anchor_y: float = 0.0) -> Image.Image:
    """Fill width x height with a crop of img, anchored at a fraction."""
    src_ratio = img.width / img.height
    dst_ratio = width / height
    if src_ratio > dst_ratio:
        new_w = int(img.height * dst_ratio)
        left = int((img.width - new_w) * anchor_x)
        left = max(0, min(img.width - new_w, left))
        box = (left, 0, left + new_w, img.height)
    else:
        new_h = int(img.width / dst_ratio)
        top = int((img.height - new_h) * anchor_y)
        top = max(0, min(img.height - new_h, top))
        box = (0, top, img.width, top + new_h)
    return img.crop(box).resize((width, height), Image.LANCZOS)


def scrim(canvas: Image.Image, side: str = "left", strength: int = 235) -> None:
    """Darken one edge so the text has something to sit on."""
    overlay = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(overlay)
    w, h = canvas.size
    if side == "left":
        for x in range(w):
            t = 1 - (x / (w * 0.72))
            d.line([(x, 0), (x, h)], fill=(PLUM_DEEP[0], PLUM_DEEP[1], PLUM_DEEP[2],
                                          int(strength * max(0.0, t) ** 1.4)))
    else:  # bottom
        for y in range(h):
            t = (y - h * 0.35) / (h * 0.65)
            d.line([(0, y), (w, y)], fill=(PLUM_DEEP[0], PLUM_DEEP[1], PLUM_DEEP[2],
                                          int(strength * max(0.0, min(1.0, t)) ** 1.5)))
    canvas.paste(Image.alpha_composite(canvas.convert("RGBA"), overlay).convert("RGB"), (0, 0))


def plum_bg(size: tuple[int, int]) -> Image.Image:
    """The deep plum field the wordmark sits on."""
    w, h = size
    canvas = Image.new("RGB", (w, h))
    d = ImageDraw.Draw(canvas)
    for y in range(h):
        t = y / max(1, h - 1)
        d.line([(0, y), (w, y)],
               fill=(int(30 + (16 - 30) * t), int(21 + (11 - 21) * t), int(35 + (19 - 35) * t)))
    return canvas


def build(width: int, height: int, square: bool = False) -> Image.Image:
    img = shot("03-keep.png")

    if not square:
        # landscape: plum panel on the left, the real app on the right
        panel_w = int(width * 0.44)
        canvas = plum_bg((width, height))
        app_w = width - panel_w
        canvas.paste(cover_crop(img, app_w, height, anchor_x=0.55, anchor_y=0.0), (panel_w, 0))
        d = ImageDraw.Draw(canvas)
        # a hairline between the two
        d.line([(panel_w, 0), (panel_w, height)], fill=(58, 44, 64), width=2)

        pad = 58
        title_font = font(SANS, 76)
        y = 150
        tracked(d, (pad, y), "LOCKET", title_font, CREAM, 6)
        y += 92
        sub = font(MONO, 21)
        tracked(d, (pad, y), "the safe place for", sub, BRASS, 1.1)
        y += 34
        tracked(d, (pad, y), "your AI companion", sub, BRASS, 1.1)
        y += 56
        body = font(SANS, 25)
        for line in ["Nobody else decides", "who he is today. He runs",
                     "on your own machine — no account,",
                     "no server, no subscription."]:
            d.text((pad, y), line, font=body, fill=(214, 204, 212))
            y += 35
    else:
        # square: the real app on top, plum below
        app_h = int(height * 0.56)
        canvas = plum_bg((width, height))
        canvas.paste(cover_crop(img, width, app_h, anchor_x=0.32, anchor_y=0.08), (0, 0))
        d = ImageDraw.Draw(canvas)
        d.line([(0, app_h), (width, app_h)], fill=(58, 44, 64), width=2)

        pad = 62
        title_font = font(SANS, 92)
        y = app_h + 58
        tracked(d, (pad, y), "LOCKET", title_font, CREAM, 7)
        y += 108
        sub = font(MONO, 25)
        tracked(d, (pad, y), "the safe place for your AI companion", sub, BRASS, 1.2)
        y += 50
        body = font(SANS, 27)
        for line in ["Nobody else decides who he is today.",
                     "He runs on your own machine. No account,",
                     "no server, no subscription."]:
            d.text((pad, y), line, font=body, fill=(214, 204, 212))
            y += 38

    d = ImageDraw.Draw(canvas)
    # ── the price, bottom right ──
    price_font = font(MONO, 30 if not square else 34)
    w_lab = d.textlength(PRICE, font=price_font)
    bx1 = width - (62 if square else 58)
    bx0 = int(bx1 - w_lab - 34)
    by1 = height - (52 if square else 46)
    by0 = by1 - 44
    d.rounded_rectangle([bx0, by0, bx1, by1], radius=9, fill=BRASS)
    d.text((bx0 + 17, by0 + 8), PRICE, font=price_font, fill=(24, 16, 22))

    cap = "the app + the Keeper Kit"
    cf = font(MONO, 15 if not square else 17)
    cw = d.textlength(cap, font=cf)
    d.text((bx0 - cw - 14, by0 + 14), cap, font=cf, fill=(186, 172, 184))

    return canvas


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    cover = build(1200, 630, square=False)
    cover.save(OUT / "cover.png", optimize=True)
    print("wrote", OUT / "cover.png", cover.size)

    thumb = build(1200, 1200, square=True)
    thumb.save(OUT / "thumbnail.png", optimize=True)
    print("wrote", OUT / "thumbnail.png", thumb.size)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
