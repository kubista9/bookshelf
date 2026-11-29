from __future__ import annotations

import io
import os


FONT_CANDIDATES = {
    True: ["/System/Library/Fonts/Supplemental/Georgia Bold.ttf", "/Library/Fonts/Georgia Bold.ttf", r"C:\Windows\Fonts\georgiab.ttf",
           "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    False: ["/System/Library/Fonts/Supplemental/Georgia.ttf", "/Library/Fonts/Georgia.ttf", r"C:\Windows\Fonts\georgia.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
}


def _font(size, bold=True):
    from PIL import ImageFont
    for f in FONT_CANDIDATES[bold] + FONT_CANDIDATES[not bold]:
        if os.path.exists(f):
            return ImageFont.truetype(f, size)
    return ImageFont.load_default(size=size)


def _wrap(draw, text, font, width):
    words, lines, cur = text.split(), [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if draw.textlength(trial, font=font) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines


def make_banded_cover(picture: bytes, title: str, authors: list[str], size=(1264, 1680)) -> bytes:
    from PIL import Image, ImageDraw
    W, H = size
    img = Image.new("RGB", size, "white")
    band_top = int(H * 0.58)
    pic = Image.open(io.BytesIO(picture)).convert("RGB")
    tw, th = W, band_top
    f = max(tw / pic.width, th / pic.height)
    pic = pic.resize((int(pic.width * f) + 1, int(pic.height * f) + 1), Image.LANCZOS)
    left, top = (pic.width - tw) // 2, (pic.height - th) // 3
    img.paste(pic.crop((left, top, left + tw, top + th)), (0, 0))
    d = ImageDraw.Draw(img)
    d.line([0, band_top, W, band_top], fill="black", width=6)
    margin = int(W * 0.08)
    main = title.partition(": ")[0]
    area_h = H * 0.27
    for fs in range(int(W * 0.11), 40, -4):
        font = _font(fs)
        lines = _wrap(d, main, font, W - 2 * margin)
        lh = int(fs * 1.15)
        if len(lines) * lh <= area_h and all(d.textlength(x, font=font) <= W - 2 * margin for x in lines):
            break
    y = band_top + int(H * 0.035)
    for ln in lines:
        d.text(((W - d.textlength(ln, font=font)) / 2, y), ln, font=font, fill="black")
        y += lh
    afont = _font(int(W * 0.05), bold=False)
    author = ", ".join(authors)
    ay = max(int(H * 0.92), y + 20)
    for ln in _wrap(d, author, afont, W - 2 * margin)[:1]:
        d.text(((W - d.textlength(ln, font=afont)) / 2, ay), ln, font=afont, fill="black")
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    return buf.getvalue()


def make_text_cover(title: str, authors: list[str], size=(1264, 1680)) -> bytes:
    from PIL import Image, ImageDraw
    W, H = size
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    margin = int(W * 0.1)
    main, _, sub = title.partition(": ")
    if not sub and len(title) > 60 and " - " in title:
        main, _, sub = title.partition(" - ")
    for fs in range(int(W * 0.12), 40, -6):
        font = _font(fs)
        lines = _wrap(d, main, font, W - 2 * margin)
        line_h = int(fs * 1.18)
        if len(lines) * line_h <= H * 0.45 and all(d.textlength(x, font=font) <= W - 2 * margin for x in lines):
            break
    y = int(H * 0.2)
    for ln in lines:
        d.text(((W - d.textlength(ln, font=font)) / 2, y), ln, font=font, fill="black")
        y += line_h
    if sub:
        sfont = _font(max(40, int(fs * 0.42)), bold=False)
        y += int(fs * 0.3)
        for ln in _wrap(d, sub, sfont, W - 2 * margin)[:4]:
            d.text(((W - d.textlength(ln, font=sfont)) / 2, y), ln, font=sfont, fill=(70, 70, 70))
            y += int(sfont.size * 1.25)
    d.line([W * 0.4, y + 50, W * 0.6, y + 50], fill="black", width=3)
    afont = _font(int(W * 0.055), bold=False)
    ay = max(int(H * 0.82), y + 110)
    for ln in _wrap(d, ", ".join(authors), afont, W - 2 * margin)[:2]:
        d.text(((W - d.textlength(ln, font=afont)) / 2, ay), ln, font=afont, fill="black")
        ay += int(afont.size * 1.3)
    buf = io.BytesIO()
    img.save(buf, "JPEG", quality=92)
    return buf.getvalue()
