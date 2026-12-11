"""The original, layer-based UR Pillow preview renderer (local templates only)."""
from __future__ import annotations

import hashlib
import math
import os
from functools import lru_cache
from io import BytesIO
from pathlib import Path

from fontTools.ttLib import TTFont, TTLibError
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont, ImageOps

from hvv_acgn_catalog import Card
from hvv_acgn_catalog.profile import CardProfile
from hvv_acgn_catalog.ur_layout import LAYERS, RUNS, SIZE, parse_layout

from .render_card import _AXES, _MAX_ART_PIXELS, _MAX_ART_SIDE, _card_note, _label, _number, _readings, _talents

S = 2  # Supersampling above the 2× browser export.
_PALETTE = {"N": "#d362a1", "R": "#5082d3", "SR": "#8c54d2", "SSR": "#b88624", "UR": "#e84983"}


def _small_file(path: Path, maximum: int) -> bytes:
    if not path.is_file() or path.stat().st_size > maximum:
        raise ValueError(f"missing or oversized UR template file: {path.name}")
    with path.open("rb") as stream:
        data = stream.read(maximum + 1)
    if len(data) > maximum:
        raise ValueError(f"oversized UR template file: {path.name}")
    return data


@lru_cache(maxsize=256)
def _font(path: Path, size: int, modtime: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(path), max(1, size))


class _Text:
    def __init__(self, fonts: tuple[Path, Path], custom: bool) -> None:
        pairs = [fonts] if custom else []
        if os.name == "nt":
            root = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
            pairs += [(root / regular, root / bold) for regular, bold in (
                ("segoeui.ttf", "segoeuib.ttf"), ("msyh.ttc", "msyhbd.ttc"), ("YuGothM.ttc", "YuGothB.ttc"),
            )]
        pairs.append(fonts)
        self.chains = []
        self.stamps = []
        for weight in (0, 1):
            chain = []
            for path in dict.fromkeys(pair[weight].resolve() for pair in pairs):
                try:
                    stamp = path.stat()
                    with TTFont(path, fontNumber=0, lazy=True) as face:
                        cmap = frozenset(face.getBestCmap() or ())
                    _font(path, 16, stamp.st_mtime_ns)
                except (OSError, TTLibError, ValueError):
                    continue
                chain.append((path, stamp.st_mtime_ns, cmap))
                self.stamps.append((str(path), stamp.st_mtime_ns, stamp.st_size))
            if not chain:
                raise ValueError("no usable font for the UR template")
            self.chains.append(chain)

    def parts(self, text: str, spec: dict, size: float) -> list[tuple[ImageFont.FreeTypeFont, str]]:
        candidates = self.chains[spec["weight"] >= 600]
        runs = []
        for char in text:
            path, mtime, _ = next((font for font in candidates if ord(char) in font[2]), candidates[0])
            if not spec["spacing"] and runs and runs[-1][0] == path:
                runs[-1][2] += char
            else:
                runs.append([path, mtime, char])
        return [(_font(path, round(size * S), mtime), value) for path, mtime, value in runs]

    def width(self, text: str, spec: dict, size: float | None = None) -> float:
        parts = self.parts(text, spec, spec["size"] if size is None else size)
        return sum(face.getlength(value) for face, value in parts) / S + spec["spacing"] * len(parts)

    def shrink(self, text: str, spec: dict, limit: float, min_scale: float) -> tuple[str, float]:
        size = spec["size"]
        while size > spec["size"] * min_scale and self.width(text, spec, size) > limit:
            size -= .5
        if self.width(text, spec, size) <= limit:
            return text, size
        while text and self.width(text + "…", spec, size) > limit:
            text = text[:-1].rstrip()
        return text + "…", size

    def put(self, draw, text, spec, *, x=None, y=None, size=None, color=None) -> None:
        x = spec["x"] if x is None else x
        y = spec["baseline"] if y is None else y
        size = spec["size"] if size is None else size
        color = tuple(spec["color"]) if color is None else color
        if color == (0, 0, 0, 0):
            color = "#ad5487"
        for face, chunk in self.parts(text, spec, size):
            draw.text((x * S, y * S), chunk, font=face, anchor="ls", fill=color)
            x += face.getlength(chunk) / S + spec["spacing"]


def _model(card: Card, profile: CardProfile) -> dict:
    def short(value: str) -> str:
        return value[:19] + "…" if len(value) > 20 else value

    name, ja, work = (_label(value, 160) for value in (card.name, card.ja, card.work))
    first = " · ".join(filter(None, (short(ja) if ja != name else "", short(work))))
    year = _number(profile.year, 1, 9999)
    details = " · ".join(filter(None, (f"{year}年" if year else "", _label(profile.media, 30),
                                      _label(profile.gender, 10))))
    rank, position, count = (_number(value, 1, 2**63 - 1)
                             for value in (profile.rank, profile.work_rank, profile.work_count))
    score = _number(profile.score, 0, 100)
    note_title, note = _card_note(profile)
    if note_title == "愿望":
        note = f"「{note}」"
    talents = _talents(profile)[:3]
    return {
        "serial": [[f"NO. {card.id:06d}"]], "grade": [["UR"]], "name": [[name or f"#{card.id}"]],
        "score": [[str(score) if score is not None else "—"]], "origin": [[first, details]],
        "rankTitles": [["人气排名"], ["作品内排名"], ["登场年份"]],
        "rankValues": [["第", f"{rank:,}", "名"] if rank else ["", "—", ""],
                       [f"{position:,}", f" / {count:,}" if count else ""] if position else ["—", ""],
                       [str(year), "年"] if year else ["未详", ""]],
        "wishTitle": [[note_title]], "wish": [[note]],
        "chartTitles": [[title] for title in _AXES], "tagsTitle": [["天赋"]],
        "tagGrades": [[tier] for _, tier in talents], "tagNames": [[name] for name, _ in talents],
    }


def _art(base: Image.Image, path: Path, layout: dict) -> None:
    with Image.open(path, formats=("WEBP", "PNG", "JPEG", "GIF", "BMP", "AVIF")) as raw:
        if raw.width * raw.height > _MAX_ART_PIXELS or max(raw.size) > _MAX_ART_SIDE:
            raise ValueError("artwork exceeds the UR template pixel limit")
        art = raw.convert("RGB")
    x, y, w, h = map(round, layout["artBox"])
    size = (w, h)
    panel = ImageOps.fit(art, size, Image.Resampling.LANCZOS, centering=(.5, .15))
    ratio, box_ratio = art.height / art.width, h / w
    if ratio > 1.8 or ratio < .6 or max(ratio / box_ratio, box_ratio / ratio) > 1.6:
        panel = ImageEnhance.Color(panel.filter(ImageFilter.GaussianBlur(24))).enhance(1.15)
        front = ImageOps.contain(art, size, Image.Resampling.LANCZOS)
        panel.paste(front, ((w - front.width) // 2, (h - front.height) // 2))
    mask = Image.new("L", (w * S, h * S))
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, mask.width - 1, mask.height - 1), fill=255,
                                            radius=layout["artRadius"] * S)
    base.paste(panel, (x, y), mask.resize(size, Image.Resampling.LANCZOS))


def _chart(canvas: Image.Image, layout: dict, values: list[tuple[int, str]]) -> None:
    x, y, w, h = layout["svg"]
    zoom = min(w / 240, h / 160)
    cx, cy = x + w / 2, y + h / 2
    directions = [(math.sin(i * math.pi / 3), -math.cos(i * math.pi / 3)) for i in range(6)]
    full = 45 if max(score for score, _ in values) > 100 else 58

    def point(i, score):
        reach = full * max(0, score) / 100 if score <= 100 else full + (58 - full) * min(1, (score - 100) / 80)
        dx, dy = directions[i]
        return (cx + reach * dx * zoom) * S, (cy + reach * dy * zoom) * S

    shape = layout["shape"]
    ink = shape["grid"][:3]
    grid = Image.new("RGBA", canvas.size)
    draw = ImageDraw.Draw(grid)
    for ring in (25, 50, 75, 100):
        vertices = [point(i, ring) for i in range(6)]
        draw.line(vertices + vertices[:1], fill=(*ink, 87 if ring == 100 else 33), width=2 * S, joint="curve")
    for i, (score, _) in enumerate(values):
        draw.line([(cx * S, cy * S), point(i, max(100, score))], fill=(*ink, 33), width=2 * S)
    canvas.alpha_composite(grid)
    vertices = [point(i, score) for i, (score, _) in enumerate(values)]
    readings = Image.new("RGBA", canvas.size)
    draw = ImageDraw.Draw(readings)
    draw.polygon(vertices, fill=tuple(shape["fill"]))
    draw.line(vertices + vertices[:1], fill=tuple(shape["stroke"]), width=round(2.8 * S), joint="curve")
    for (x, y), (_, tier) in zip(vertices, values):
        radius = (2.4 if tier == "N" else 3.4) * zoom * S
        shade = shape.get("fill" + tier)
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=tuple(shade) if shade else _PALETTE[tier],
                     outline=tuple(shape["dot"]), width=max(1, round(zoom * S)))
    canvas.alpha_composite(readings)


def _clear_unused_tags(base: Image.Image, layout: dict, visible: int) -> None:
    # The exported base contains three baked chip backgrounds. Restore the paper
    # from the clean rails on either side when a character has fewer talents.
    desc = layout["text"]
    if visible >= len(desc["tagNames"]):
        return
    x, _, width, _ = layout["wishBox"]
    left, right = max(1, math.floor(x) - 8), min(base.width - 1, math.ceil(x + width) + 8)
    middle = (left + right) // 2
    if not left < middle < right:
        return
    ramp = Image.linear_gradient("L").transpose(Image.Transpose.ROTATE_90)
    for (name,), (grade,) in zip(desc["tagNames"][visible:], desc["tagGrades"][visible:]):
        y, size = name["baseline"], name["size"]
        top = max(0, math.floor(y - 1.4 * size))
        bottom = min(base.height - 24, math.ceil(y + 1.06 * size))
        if bottom <= top:
            continue
        span = (right - left, bottom - top)
        paper = Image.composite(base.crop((right, top, right + 1, bottom)).resize(span),
                                base.crop((left - 1, top, left, bottom)).resize(span), ramp.resize(span))
        start, end = (left, middle) if grade["x"] < middle else (middle, right)
        base.paste(paper.crop((start - left, 0, end - left, span[1])), (start, top))


class URTemplate:
    """A reusable blank template, loaded once; only Pillow and local files are needed to render."""

    def __init__(self, directory: Path, fonts: tuple[Path, Path], *, custom_font: bool = False) -> None:
        payload = _small_file(directory / "ur-layout.json", 64 * 1024)
        self.layout = parse_layout(payload)
        digest = hashlib.sha256(payload)
        layers = []
        for name in LAYERS:
            data = _small_file(directory / name, 4 * 1024 * 1024)
            try:
                with Image.open(BytesIO(data), formats=("PNG",)) as layer:
                    if layer.size != SIZE:
                        raise ValueError(f"UR template layer {name} must be {SIZE[0]}×{SIZE[1]}")
                    layers.append(layer.convert("RGBA"))
            except (OSError, SyntaxError, Image.DecompressionBombError) as exc:
                raise ValueError(f"undecodable UR template layer: {name}") from exc
            digest.update(data)
        self.base, self.overlay, self.foil, self.score_ink = layers
        self.text = _Text(fonts, custom_font)
        self.cache_key = ("ur-preview-1", digest.hexdigest(), tuple(self.text.stamps))

    def _labels(self, canvas: Image.Image, values: list[tuple[int, str]]) -> None:
        draw = ImageDraw.Draw(canvas)
        layout, text = self.layout, self.text
        desc, badge = layout["text"], layout["badge"]
        for i, specs in enumerate(desc["chartValues"]):
            score, tier = values[i] if values else ("—", "N")
            spec, value = specs[0], str(score)
            box = layout["radarLabels"][i]
            center = box[0] + box[2] / 2
            show_badge = badge is not None and tier != "N"
            bw = max(badge["box"][2], text.width(tier, badge["run"]) + 5) if show_badge else 0
            gap = 6 if bw else 0
            tw = text.width(value, spec)
            x = center - (tw + gap + bw) / 2
            if i in (0, 3):
                label = desc["chartTitles"][i][0]
                delta = (text.width(_AXES[i], label) + 10) / 2
                text.put(draw, _AXES[i], label, x=x - delta)
                x += delta
            color = None
            if tier != layout["referenceTiers"][i]:
                color = tuple(desc["chartValues"][0][0]["color"]) if tier == "N" else _PALETTE[tier]
            text.put(draw, value, spec, x=x, color=color)
            if show_badge:
                bh = badge["box"][3]
                bx, y = x + tw + gap, spec["baseline"] - bh
                bg = tuple(badge["bg"]) if tier == "R" and badge["bg"][3] else _PALETTE[tier]
                draw.rounded_rectangle((bx * S, y * S, (bx + bw) * S, (y + bh) * S), radius=2 * S, fill=bg)
                text.put(draw, tier, badge["run"], x=bx + (bw - text.width(tier, badge["run"])) / 2,
                         y=y + bh - 2, color="#ffffff")

    def render(self, card: Card, profile: CardProfile, artwork: Path) -> bytes:
        layout, text = self.layout, self.text
        base = self.base.copy()
        try:
            _art(base, artwork, layout)
        except Image.DecompressionBombError as exc:
            raise ValueError("artwork exceeds the UR template pixel limit") from exc
        base.alpha_composite(self.overlay)
        desc, model = layout["text"], _model(card, profile)
        _clear_unused_tags(base, layout, len(model["tagNames"]))
        canvas = Image.new("RGBA", (base.width * S, base.height * S))
        values = _readings(profile)
        if values:
            _chart(canvas, layout, values)
        draw = ImageDraw.Draw(canvas)
        for key in RUNS:
            if key in ("score", "chartValues"):
                continue
            for i, (specs, runs) in enumerate(zip(desc[key], model[key])):
                if key == "chartTitles" and i in (0, 3):
                    continue
                if key == "rankValues":
                    center = (specs[0]["x"] + specs[-1]["x"] + specs[-1]["w"]) / 2
                    x = center - sum(text.width(value, spec) for spec, value in zip(specs, runs)) / 2
                    for spec, value in zip(specs, runs):
                        text.put(draw, value, spec, x=x)
                        x += text.width(value, spec)
                    continue
                for spec, value in zip(specs, runs):
                    size, y = spec["size"], spec["baseline"]
                    if key == "name":
                        space = desc["score"][0][0]["x"] - spec["x"] - 9
                        ratio = 5.9 / 8.6 if len(value) > 14 else 7 / 8.6 if len(value) > 8 else 1
                        value, size = text.shrink(value, {**spec, "size": size * ratio}, space, .65)
                        y -= (spec["size"] - size) * .38
                    elif key == "origin":
                        value, size = text.shrink(value, spec, layout["originBox"][2], 1)
                    elif key == "wish":
                        x, _, w, _ = layout["wishBox"]
                        value, size = text.shrink(value, spec, w - 2 * (spec["x"] - x), .84)
                    elif key == "tagNames":
                        value, size = text.shrink(value, spec, max(spec["boxWidth"], 130), .85)
                    text.put(draw, value, spec, size=size, y=y)
        if not model["tagNames"]:
            label = desc["tagsTitle"][0][0]
            text.put(draw, "无", label, y=min(label["baseline"] + 30, base.height - 24))
        if score := model["score"][0][0]:
            mask = Image.new("RGBA", canvas.size)
            text.put(ImageDraw.Draw(mask), score, desc["score"][0][0], color="white")
            ink = self.score_ink.resize(canvas.size, Image.Resampling.BILINEAR)
            ink.putalpha(ImageChops.multiply(ink.getchannel("A"), mask.getchannel("A")))
            canvas.alpha_composite(ink)
        self._labels(canvas, values)
        base.alpha_composite(canvas.resize(base.size, Image.Resampling.LANCZOS))
        base.alpha_composite(self.foil)
        with BytesIO() as png:
            base.convert("RGB").save(png, format="PNG", optimize=True)
            return png.getvalue()
