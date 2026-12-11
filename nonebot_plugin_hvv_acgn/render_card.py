"""Standalone, asset-free card layout over a caller-supplied portrait."""
from __future__ import annotations

import math
import os
import re
import sys
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from unicodedata import category

from PIL import Image, ImageChops, ImageColor, ImageDraw, ImageFilter, ImageFont, ImageOps

from hvv_acgn_catalog import Card
from hvv_acgn_catalog.profile import CardProfile

__all__ = ["resolve_fonts", "render_card"]

_SCALE = 2
_WIDTH = 544
_LEFT, _RIGHT = 44, 500
_CONTENT = _RIGHT - _LEFT
_ART = (60, 22, 484, 588)
_PANEL_TOP = 598
_MAX_ART_PIXELS = 16_000_000
_MAX_ART_SIDE = 16_384
_MAX_ID = 2**63 - 1
_MAX_TALENTS = 12
_AXES = ("战力", "智力", "羁绊", "人气", "幸运", "魅力")
_RANK_HEIGHT, _NOTE_HEIGHT, _RADAR_HEIGHT = 68, 64, 304
_NOTE_STEP = 22
_CHIP_HEIGHT, _CHIP_GAP, _CHIP_HEADER = 42, 10, 26
_GAP = 12
_INK, _MUTED = "#232748", "#515a78"


@dataclass(frozen=True)
class _Finish:
    paper: str
    rim: str
    accent: str
    ink: str
    plate: tuple[str, ...]
    enamel: tuple[str, ...]


_FINISHES = {
    "N": _Finish("#fcf6f8", "#d5a4ba", "#b05b87", "#813c61",
                 ("#f9ebe4", "#e8c9d7", "#e4d8e2"), ("#aa507b", "#8d416c")),
    "R": _Finish("#f4f8ff", "#8eb6ed", "#4f82c6", "#2b5494",
                 ("#e8f8ff", "#b9dcf9", "#afc6f1"), ("#3f7cbd", "#3b57a9")),
    "SR": _Finish("#f9f5ff", "#bc98e4", "#8653c5", "#65379a",
                  ("#f2daff", "#c5b5ef", "#b6a5dd"), ("#a45dc1", "#6241ad")),
    "SSR": _Finish("#fff9ed", "#d5a550", "#a97827", "#795018",
                   ("#fff2bd", "#e6bc69", "#c99648"), ("#e5aa50", "#ffe094", "#d1974a")),
    "UR": _Finish("#f9f6fa", "#f0a4c7", "#d83b86", "#a52a65",
                  ("#ffebc9", "#eaf3d7", "#c5eee7", "#cbe6ef"),
                  ("#f23b80", "#ffb527", "#56bd90")),
}


def _font_pairs() -> list[tuple[Path, Path]]:
    if sys.platform == "win32":
        root = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
        return [(root / "msyh.ttc", root / "msyhbd.ttc"), (root / "Deng.ttf", root / "Dengb.ttf")]
    if sys.platform == "darwin":
        root = Path("/System/Library/Fonts")
        return [
            (root / "PingFang.ttc", root / "PingFang.ttc"),
            (root / "Supplemental/PingFang.ttc", root / "Supplemental/PingFang.ttc"),
            (root / "STHeiti Light.ttc", root / "STHeiti Medium.ttc"),
            (root / "Supplemental/Songti.ttc", root / "Supplemental/Songti.ttc"),
        ]
    root = Path("/usr/share/fonts")
    pairs = [
        (root / folder / "NotoSansCJK-Regular.ttc", root / folder / "NotoSansCJK-Bold.ttc")
        for folder in ("opentype/noto", "truetype/noto", "noto-cjk", "google-noto-cjk", "google-noto-sans-cjk-fonts")
    ]
    variable = root / "google-noto-sans-cjk-vf-fonts/NotoSansCJK-VF.ttc"
    return [*pairs, (variable, variable)]


def _check_font(path: Path) -> None:
    if not path.is_file():
        raise OSError(f"not a font file: {path}")
    ImageFont.truetype(str(path), 16)


def resolve_fonts(path: Path | None = None) -> tuple[Path, Path]:
    """Return readable regular and bold CJK font files, preferring an explicit override."""
    if path is not None:
        path = Path(path).expanduser()
        try:
            _check_font(path)
        except OSError as exc:
            raise OSError(f"could not load card font {path}; choose a readable CJK TTF, TTC or OTF file") from exc
        return path, path
    for regular, bold in _font_pairs():
        try:
            _check_font(regular)
        except OSError:
            continue
        if bold != regular:
            try:
                _check_font(bold)
            except OSError:
                bold = regular
        return regular, bold
    raise OSError("no usable CJK font found; configure a font file or install Microsoft YaHei, Noto Sans CJK or PingFang")


def _label(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    text = " ".join("".join(
        ch for ch in value[:limit] if ch.isspace() or category(ch) not in {"Cc", "Cf", "Cs"}
    ).split())
    return text + "…" if text and len(value) > limit else text


def _number(value: object, minimum: int, maximum: int) -> int | None:
    return value if type(value) is int and minimum <= value <= maximum else None


def _tier(value: object) -> str:
    tier = value[:8].strip().upper() if isinstance(value, str) else ""
    return tier if tier in _FINISHES else "N"


def _readings(profile: CardProfile) -> list[tuple[int, str]]:
    if not isinstance(profile.radar, (tuple, list)) or len(profile.radar) != len(_AXES):
        return []
    values = []
    for item in profile.radar:
        score = _number(getattr(item, "score", None), 0, 255)
        if score is None:
            return []
        values.append((score, _tier(getattr(item, "tier", None))))
    return values


def _talents(profile: CardProfile) -> list[tuple[str, str]]:
    if not isinstance(profile.talents, (tuple, list)):
        return []
    return [(name, _tier(getattr(item, "tier", None))) for item in profile.talents[:_MAX_TALENTS]
            if (name := _label(getattr(item, "name", None), 100))]


def _ranks(profile: CardProfile, year: int | None) -> list[tuple[str, str]]:
    rank = _number(profile.rank, 1, _MAX_ID)
    position = _number(profile.work_rank, 1, _MAX_ID)
    count = _number(profile.work_count, 1, _MAX_ID)
    work_rank = str(position) if position is not None else "未详"
    if count is not None and (position is None or count >= position):
        work_rank += f" / {count}"
    return [("人气排名", f"第{rank}名" if rank is not None else "未详"),
            ("作品内排名", work_rank), ("登场年份", f"{year}年" if year is not None else "未详")]


def _px(value: float) -> int:
    return round(value * _SCALE)


def _alpha(color: str, opacity: int) -> tuple[int, int, int, int]:
    r, g, b = ImageColor.getrgb(color)
    return r, g, b, opacity


def _gradient(size: tuple[int, int], colors: tuple[str, ...], slope: float = 0,
              span: tuple[float, float] | None = None) -> Image.Image:
    """Sample an RGBA ramp along x + slope*y (in layout pixels)."""
    stops = [ImageColor.getcolor(color, "RGBA") for color in colors]
    ramp = []
    for i in range(257):
        at = i * (len(stops) - 1) / 256
        before = min(int(at), len(stops) - 2)
        ramp.append(tuple(round(a + (b - a) * (at - before)) for a, b in zip(stops[before], stops[before + 1])))
    w, h = size
    if not slope and span is None:
        strip = Image.new("RGBA", (len(ramp), 1))
        strip.putdata(ramp)
        return strip.resize(size, Image.Resampling.BILINEAR)
    start, end = span or (0., (w + slope * h) / _SCALE)
    factor = 256 / (end - start)
    sw, sh = max(2, w // 8), max(2, h // 8)
    columns = [((i + .5) * w / (sw * _SCALE) - start) * factor for i in range(sw)]
    rows = [(j + .5) * h * slope / (sh * _SCALE) * factor for j in range(sh)]
    field = Image.new("RGBA", (sw, sh))
    field.putdata([ramp[max(0, min(256, round(x + y)))] for y in rows for x in columns])
    return field.resize(size, Image.Resampling.BILINEAR)


def _ink_width(text: str, font: ImageFont.FreeTypeFont) -> float:
    left, _, right, _ = font.getbbox(text)
    return (right - left) / _SCALE


class _Face:
    """Draw in card coordinates, downsampling the finished face for crisp edges."""

    def __init__(self, height: int, fonts: tuple[Path, Path], finish: _Finish) -> None:
        self.finish = finish
        self.height = height
        self.image = Image.new("RGB", (_px(_WIDTH), _px(height)), "#e4e1ea")
        self.draw = ImageDraw.Draw(self.image, "RGBA")
        self.paths = fonts
        self.fonts: dict[tuple[Path, int], ImageFont.FreeTypeFont] = {}

    def rounded(self, box, radius, fill=None, outline=None, width=1) -> None:
        self.draw.rounded_rectangle(tuple(map(_px, box)), _px(radius), fill, outline, _px(width))

    def line(self, points, fill, width=1) -> None:
        self.draw.line([(_px(x), _px(y)) for x, y in points], fill, width=_px(width), joint="curve")

    def polygon(self, points, fill) -> None:
        self.draw.polygon([(_px(x), _px(y)) for x, y in points], fill=fill)

    def dot(self, x, y, radius, fill, outline=None) -> None:
        self.draw.ellipse(tuple(map(_px, (x - radius, y - radius, x + radius, y + radius))),
                          fill, outline, width=_SCALE)

    def paste(self, box, radius, image: Image.Image) -> None:
        mask = Image.new("L", image.size)
        ImageDraw.Draw(mask).rounded_rectangle((0, 0, mask.width - 1, mask.height - 1), _px(radius), fill=255)
        if image.mode == "RGBA":
            mask = ImageChops.multiply(mask, image.getchannel("A"))
        self.image.paste(image, (_px(box[0]), _px(box[1])), mask)

    def glaze(self, box, radius, colors, slope=0, span=None) -> None:
        x0, y0, x1, y1 = map(_px, box)
        self.paste(box, radius, _gradient((x1 - x0, y1 - y0), colors, slope, span))

    def font(self, size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
        key = self.paths[bold], _px(size)
        if key not in self.fonts:
            self.fonts[key] = ImageFont.truetype(str(key[0]), key[1])
        return self.fonts[key]

    def fit(self, text: str, width: float, size: int, bold: bool = False,
            min_size: int | None = None) -> tuple[str, ImageFont.FreeTypeFont]:
        font = self.font(size, bold)
        natural = _ink_width(text, font)
        if natural <= width:
            return text, font
        if min_size is not None:
            font = self.font(max(min_size, int(size * width / natural)), bold)
            if _ink_width(text, font) <= width:
                return text, font
        text = text.removesuffix("…")
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if _ink_width(text[:mid].rstrip() + "…", font) <= width:
                lo = mid
            else:
                hi = mid - 1
        return text[:lo].rstrip() + "…", font

    def ink(self, x, y, text, font, color, *, align="left", stroke=None) -> None:
        left, top, right, bottom = font.getbbox(text)
        offset = (right - left) / 2 if align == "center" else right - left if align == "right" else 0
        self.draw.text((_px(x) - left - offset, _px(y) - (top + bottom) / 2), text, color, font=font,
                       stroke_width=bool(stroke), stroke_fill=stroke)

    def text(self, x, y, text, size, color=_INK, *, bold=False, align="left", width=_CONTENT,
             min_size=None, stroke=None) -> None:
        if text:
            text, font = self.fit(text, width, size, bold, min_size)
            self.ink(x, y, text, font, color, align=align, stroke=stroke)


def _portrait(path: Path, paper: str) -> Image.Image:
    x0, y0, x1, y1 = _ART
    size = (_px(x1 - x0), _px(y1 - y0))
    try:
        # Restrict decoders to raster formats that do not invoke external tools.
        with Image.open(path, formats=("WEBP", "PNG", "JPEG", "GIF", "BMP", "AVIF")) as raw:
            w, h = raw.size
            if w * h > _MAX_ART_PIXELS or max(w, h) > _MAX_ART_SIDE:
                raise ValueError(f"card artwork exceeds the 16 megapixel or {_MAX_ART_SIDE}px side limit: {path}")
            ImageOps.exif_transpose(raw, in_place=True)
            mode = "RGBA" if raw.has_transparency_data else "RGB"
            source = raw if raw.mode == mode else raw.convert(mode)
            canvas = Image.new("RGB", size, paper)
            ratio = (source.width / source.height) / (size[0] / size[1])
            if .78 <= ratio <= 1.26:
                front = ImageOps.fit(source, size, Image.Resampling.LANCZOS, centering=(.5, .15))
            else:
                # Preserve the whole subject in unusually wide/tall art; fill the margins with soft bleed.
                small = tuple(n // 4 for n in size)
                cover = ImageOps.fit(source, small, Image.Resampling.BILINEAR)
                bleed = Image.new("RGB", small, paper)
                bleed.paste(cover, mask=cover if mode == "RGBA" else None)
                canvas = bleed.filter(ImageFilter.GaussianBlur(12)).resize(size, Image.Resampling.BILINEAR)
                scale = min(size[0] / source.width, size[1] / source.height)
                contained = (max(1, round(source.width * scale)), max(1, round(source.height * scale)))
                front = source.resize(contained, Image.Resampling.LANCZOS)
            canvas.paste(front, ((size[0] - front.width) // 2, (size[1] - front.height) // 2),
                         front if mode == "RGBA" else None)
    except Image.DecompressionBombError as exc:
        raise ValueError(f"card artwork exceeds the 16 megapixel limit: {path}") from exc
    return canvas


def _foil(face: _Face, tier: str, body) -> None:
    if tier == "UR":
        h = body[3]
        stripes = Image.new("RGBA", (_px(_WIDTH), _px(h)), "#a4d0fe1c")
        draw = ImageDraw.Draw(stripes)
        shift = h * .63
        for x in range(-48 * math.ceil(shift / 48), _WIDTH, 48):
            draw.polygon([(_px(a), _px(b)) for a, b in ((x, 0), (x + 24, 0), (x + shift + 24, h), (x + shift, h))],
                         fill="#ffadce1c")
        face.paste(body, 24, stripes)
        face.glaze(body, 24, ("#ffe2f000", "#fab9de38", "#fc86bd9c", "#ffdc8ca4",
                              "#8ceed6ac", "#9ec2ffa4", "#d293ffb0"), .42, (595, 1075))
    elif tier == "SSR":
        face.glaze(body, 24, ("#ffd87a00", "#ffd87a00", "#fff3bd60", "#ffc46c32", "#ffe4aa00"), .5)


def _mount(face: _Face, tier: str, portrait: Image.Image) -> None:
    finish = face.finish
    body = (0, 0, _WIDTH, face.height - 3)
    face.rounded((0, 3, _WIDTH - 1, face.height - 1), 24, "#ab9db5")
    face.glaze(body, 24, finish.plate, .48)
    panel = (16, _PANEL_TOP, 528, face.height - 16)
    frame = (54, 16, 490, 594)
    for box, radius, fill in ((panel, 20, finish.paper), (frame, 19, "#f6f3fa")):
        left, top, right, bottom = box
        face.rounded((left, top + 3, right, bottom + 3), radius, _alpha(finish.ink, 40))
        face.rounded(box, radius, fill, finish.rim, 2)
        face.rounded((left + 3, top + 3, right - 3, bottom - 3), radius - 3, outline="#ffffff")
    face.paste(_ART, 13, portrait)
    _foil(face, tier, body)
    face.rounded((60, 22, 484, 588), 13, outline=_alpha(finish.ink, 42))
    face.rounded((1, 1, _WIDTH - 2, face.height - 5), 24, outline=(255, 255, 255, 115))

    # Each non-prismatic finish has a different etched motif on the portrait rails.
    rail = _alpha(finish.accent, 160)
    for x in (28, 516):
        if tier == "N":
            for y in (260, 280, 300, 320, 340):
                face.dot(x, y, 2, rail)
        elif tier == "R":
            for y in (262, 286, 310, 334):
                face.line(((x - 8, y + 5), (x + 8, y - 5)), rail, 2)
        elif tier in ("SR", "SSR"):
            ys = (184, 300, 416) if tier == "SR" else (156, 300, 444)
            for y in ys:
                face.polygon(((x, y - 13), (x + 7, y), (x, y + 13), (x - 7, y)), rail)
                face.polygon(((x, y - 6), (x + 3, y), (x, y + 6), (x - 3, y)), "#fff5e9")
            if tier == "SSR":
                for y in (184, 328):
                    face.line(((x, y), (x, y + 88)), rail)


def _identity(face: _Face, card: Card, tier: str, name: str, ja: str, work: str, details: str,
              score: int | None) -> None:
    serial = _number(card.id, 1, _MAX_ID)
    if serial is not None:
        label = f"NO. {serial:06d}"
        width = max(98, _ink_width(label, face.font(12, True)) + 16)
        face.rounded((80, 552, 80 + width, 572), 10, (35, 31, 65, 152))
        face.text(80 + width / 2, 562, label, 12, "#ffffff", bold=True, align="center")

    badge = (_LEFT, 622, _LEFT + 62, 658)
    face.rounded((_LEFT, 625, _LEFT + 62, 661), 9, (44, 27, 65, 52))
    face.glaze(badge, 9, face.finish.enamel)
    face.rounded(badge, 9, outline=(255, 255, 255, 125))
    face.text(_LEFT + 31, 640, tier, 27 if tier != "SSR" else 23, "#50300e" if tier == "SSR" else "#ffffff",
              bold=True, align="center", stroke="#854161" if tier == "UR" else None)

    value = str(score) if score is not None else "—"
    font = face.font(38, True)
    size = _ink_width(value, font)
    start = _RIGHT - size
    if tier == "UR" and score is not None:
        left, top, right, bottom = font.getbbox(value)
        mask = Image.new("L", (right - left, bottom - top))
        ImageDraw.Draw(mask).text((-left, -top), value, 255, font=font)
        paint = _gradient(mask.size, ("#d63564", "#b4634f", "#367967"))
        face.image.paste(paint, (_px(start), _px(637) - mask.height // 2), mask)
    else:
        face.ink(_RIGHT, 637, value, font, face.finish.ink, align="right")
    for x in range(math.ceil(start), _RIGHT, 7):
        face.dot(x + 1, 660, 1.5, _alpha(face.finish.accent, 120))
    face.text(117, 640, name, 36, bold=True, width=start - 139, min_size=22)

    if ja and work:
        ja, _ = face.fit(ja, _CONTENT * .48, 16)
    origin = " · ".join(part for part in (ja, work) if part)
    for i, line in enumerate(part for part in (origin, details) if part):
        face.text(_LEFT, 680 + i * 24, line, 16, _MUTED)


def _rank_row(face: _Face, y: int, cells: list[tuple[str, str]]) -> None:
    rule = _alpha(face.finish.accent, 72)
    for edge in (y, y + _RANK_HEIGHT):
        face.line(((_LEFT, edge), (_RIGHT, edge)), rule)
    width = _CONTENT / len(cells)
    for i, (label, value) in enumerate(cells):
        left = _LEFT + width * i
        if i:
            face.line(((left, y), (left, y + _RANK_HEIGHT)), rule)
        face.text(left + width / 2, y + 19, label, 14, _MUTED, align="center")
        face.text(left + width / 2, y + 44, value, 21, bold=True, align="center", width=width - 12, min_size=15)


def _card_note(profile: CardProfile) -> tuple[str, str]:
    if wish := _label(profile.wish, 400):
        return "愿望", wish
    summary = _label(profile.summary, 1600)
    # Match the viewer's way of marking Japanese (Chinese summaries can quote kana names).
    japanese = re.search(r"[ぁ-ゖ]", summary) and not re.search(r"[的是了们这个她他]", summary)
    return ("日文简介" if japanese else "简介"), summary or "暂无资料"


def _note_lines(text: str, font: ImageFont.FreeTypeFont) -> list[str]:
    lines = []
    width = _CONTENT - 24
    for i in range(3):
        if _ink_width(text, font) <= width:
            lines.append(text)
            break
        suffix = "…" if i == 2 else ""
        lo, hi = 1, len(text) - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if _ink_width(text[:mid].rstrip() + suffix, font) <= width:
                lo = mid
            else:
                hi = mid - 1
        lines.append(text[:lo].rstrip() + suffix)
        text = text[lo:].lstrip()
    return lines


def _note_tile(face: _Face, y: int, title: str, lines: list[str], height: int) -> None:
    face.rounded((_LEFT, y, _RIGHT, y + height), 10, _alpha(face.finish.accent, 20))
    face.text(_LEFT + 12, y + 17, title, 14, face.finish.ink, bold=True)
    for i, line in enumerate(lines):
        face.text(_LEFT + 12, y + 43 + i * _NOTE_STEP, line, 18, _MUTED, width=_CONTENT - 24)


def _radar_label(face: _Face, x: int, y: int, axis: str, score: int | None, tier: str, inline: bool) -> None:
    label, number = face.font(15), face.font(21, True)
    value = str(score) if score is not None else "—"
    label_width, number_width = _ink_width(axis, label), _ink_width(value, number)
    tag_width = 0 if tier == "N" else 8 + 7 * len(tier)
    width = number_width + (tag_width + 5 if tag_width else 0)
    if inline:
        start = x - (width + label_width + 10) / 2
        face.ink(start, y, axis, label, _MUTED)
        left = start + label_width + 10
    else:
        face.ink(x, y - 23, axis, label, _MUTED, align="center")
        left = x - width / 2
    ink = _INK if tier == "N" else _FINISHES[tier].ink
    face.ink(left, y, value, number, ink)
    if tag_width:
        tag_x = left + number_width + 5
        face.rounded((tag_x, y - 8, tag_x + tag_width, y + 8), 3, ink)
        face.text(tag_x + tag_width / 2, y, tier, 10, "#ffffff", bold=True, align="center")


def _radar(face: _Face, y: int, readings: list[tuple[int, str]]) -> None:
    cx, cy = _WIDTH / 2, y + 150
    radius = 110
    ordinary = 87 if any(score > 100 for score, _ in readings) else radius
    angles = [i * math.tau / 6 for i in range(6)]

    def vertex(i: int, score: int) -> tuple[float, float]:
        reach = ordinary * min(score, 100) / 100 + (radius - ordinary) * max(score - 100, 0) / 155
        return cx + math.sin(angles[i]) * reach, cy - math.cos(angles[i]) * reach

    for ring in (25, 50, 75, 100):
        points = [vertex(i, ring) for i in range(6)]
        face.line(points + points[:1], _alpha(_MUTED, 82 if ring == 100 else 37), 1.5)
    labels = readings or [(None, "N")] * len(_AXES)
    for i, (score, _) in enumerate(labels):
        face.line(((cx, cy), vertex(i, max(100, score or 0))), _alpha(_MUTED, 37), 1.5)
    if readings:
        shape = [vertex(i, score) for i, (score, _) in enumerate(readings)]
        face.polygon(shape, _alpha(face.finish.accent, 55))
        face.line(shape + shape[:1], face.finish.accent, 2.5)
        for (x, point_y), (_, tier) in zip(shape, readings):
            face.dot(x, point_y, 4 if tier == "N" else 5.5,
                     "#8993ae" if tier == "N" else _FINISHES[tier].accent, "#fff9fd")
    slots = ((272, 14), (440, 98), (440, 214), (272, 285), (104, 214), (104, 98))
    for i, ((x, offset), axis, (score, tier)) in enumerate(zip(slots, _AXES, labels)):
        _radar_label(face, x, y + offset, axis, score, tier, inline=i in (0, 3))


def _chips(face: _Face, y: int, talents: list[tuple[str, str]]) -> None:
    face.text(_LEFT, y + 9, "天赋", 14, _MUTED)
    face.line(((_LEFT + 46, y + 9), (_RIGHT, y + 9)), _alpha(face.finish.accent, 73))
    if not talents:
        face.text(_LEFT, y + 36, "无", 18, _MUTED)
        return
    width = _CONTENT if len(talents) == 1 else (_CONTENT - 8) // 2
    for i, (name, tier) in enumerate(talents):
        finish = _FINISHES[tier]
        left = _LEFT + (i % 2) * (width + 8)
        top = y + _CHIP_HEADER + (i // 2) * (_CHIP_HEIGHT + _CHIP_GAP)
        box = (left, top, left + width, top + _CHIP_HEIGHT)
        face.rounded((left, top + 3, left + width, box[3] + 3), 10, (64, 40, 63, 46))
        face.glaze(box, 10, finish.enamel)
        face.rounded(box, 10, (255, 246, 244, 126), _alpha(finish.ink, 83))
        tag_width = 20 + 9 * len(tier)
        name, font = face.fit(name, width - tag_width - 32, 23, True, 17)
        x = left + (width - tag_width - 7 - _ink_width(name, font)) / 2
        centre = top + _CHIP_HEIGHT / 2
        face.rounded((x, centre - 12, x + tag_width, centre + 12), 5, finish.ink)
        face.text(x + tag_width / 2, centre, tier, 15, "#fffafa", bold=True, align="center")
        face.ink(x + tag_width + 7, centre, name, font, finish.ink)


def render_card(card: Card, profile: CardProfile, artwork: Path, fonts: tuple[Path, Path]) -> bytes:
    """Render every information section in a 544px-wide RGB JPEG."""
    tier = _tier(card.tier)
    finish = _FINISHES[tier]
    portrait = _portrait(artwork, finish.paper)
    ja, work = _label(card.ja, 160), _label(card.work, 200)
    name = _label(card.name, 160) or ja or "未命名"
    if ja == name:
        ja = ""
    year = _number(profile.year, 1, 9999)
    details = " · ".join(part for part in (f"{year}年" if year else "", _label(profile.media, 40),
                                           _label(profile.gender, 20)) if part)
    score = _number(profile.score, 0, 999)
    cells = _ranks(profile, year)
    note_title, note = _card_note(profile)
    note_font = ImageFont.truetype(str(fonts[0]), _px(18))
    note_lines = _note_lines(note, note_font)
    note_height = _NOTE_HEIGHT + (len(note_lines) - 1) * _NOTE_STEP
    readings, talents = _readings(profile), _talents(profile)

    ranks_y = 682 + 24 * (bool(ja or work) + bool(details))
    note_y = ranks_y + _RANK_HEIGHT + _GAP
    radar_y = note_y + note_height + _GAP
    chips_y = radar_y + _RADAR_HEIGHT + _GAP
    rows = (len(talents) + 1) // 2
    height = chips_y + (62 if not rows else _CHIP_HEADER + rows * (_CHIP_HEIGHT + _CHIP_GAP) - _CHIP_GAP + 38)

    face = _Face(height, fonts, finish)
    _mount(face, tier, portrait)
    _identity(face, card, tier, name, ja, work, details, score)
    _rank_row(face, ranks_y, cells)
    _note_tile(face, note_y, note_title, note_lines, note_height)
    _radar(face, radar_y, readings)
    _chips(face, chips_y, talents)

    with BytesIO() as output:
        face.image.resize((_WIDTH, height), Image.Resampling.LANCZOS).save(
            output, format="JPEG", quality=91, subsampling=0, optimize=True,
        )
        return output.getvalue()
