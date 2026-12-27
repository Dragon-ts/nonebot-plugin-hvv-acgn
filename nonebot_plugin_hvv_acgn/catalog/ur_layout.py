"""Validate the versioned, local UR layout independently of NoneBot and Pillow."""
from __future__ import annotations

import json

from .profile import TIERS

SIZE = (544, 1360)
LAYERS = ("ur-base.png", "ur-over-art.png", "ur-foil.png", "ur-score-ink.png")
RUNS = {
    "serial": (1,), "grade": (1,), "name": (1,), "score": (1,), "origin": (2,),
    "rankTitles": (1, 1, 1), "rankValues": (3, 2, 2), "wishTitle": (1,), "wish": (1,),
    "chartTitles": (1,) * 6, "chartValues": (1,) * 6, "tagsTitle": (1,),
    "tagGrades": (1, 1, 1), "tagNames": (1, 1, 1),
}


def _finite(value, lo, hi) -> bool:
    return type(value) in (int, float) and lo <= value <= hi


def _color(value) -> bool:
    return isinstance(value, list) and len(value) == 4 and all(
        type(channel) is int and 0 <= channel <= 255 for channel in value
    )


def _box(value) -> None:
    if (not isinstance(value, list) or len(value) != 4
            or not all(_finite(item, -4096, 4096) for item in value) or min(value[2:]) <= 0):
        raise ValueError("bad UR template box")


def _run(value) -> None:
    if (not _color(value["color"]) or not _finite(value["size"], 1, 96)
            or not _finite(value["weight"], 100, 1000) or not _finite(value["spacing"], -5, 20)
            or not all(_finite(value[key], -4096, 4096) for key in ("x", "baseline", "w", "boxWidth"))):
        raise ValueError("bad UR template font metrics")


def parse_layout(data: bytes) -> dict:
    try:
        doc = json.loads(data)
        if doc.get("format", 1) != 1:
            raise ValueError("unknown UR template format")
        for key, lengths in RUNS.items():
            groups = doc["text"][key]
            if tuple(map(len, groups)) != lengths:
                raise ValueError(f"unexpected UR template text group: {key}")
            for group in groups:
                for spec in group:
                    _run(spec)
        boxes = doc["radarLabels"]
        if len(boxes) != 6:
            raise ValueError("UR template must have six radar labels")
        for box in (doc["artBox"], doc["svg"], doc["originBox"], doc["wishBox"], *boxes):
            _box(box)
        x, y, w, h = map(round, doc["artBox"])
        if not (0 <= x < x + w <= SIZE[0] and 0 <= y < y + h <= SIZE[1] and _finite(doc["artRadius"], 0, 100)):
            raise ValueError("bad UR template portrait geometry")
        shape = doc["shape"]
        colors = ("fill", "stroke", "grid", "dot", "fillN", "fillR")
        optional = ("fillSR", "fillSSR", "fillUR")
        if not all(_color(shape[key]) for key in (*colors, *(key for key in optional if key in shape))):
            raise ValueError("bad UR template radar colors")
        if doc["badge"] is not None:
            _box(doc["badge"]["box"])
            _run(doc["badge"]["run"])
            if not _color(doc["badge"]["bg"]):
                raise ValueError("bad UR template radar badge")
        # Accept original local proof bundles as well as data-free exports.
        if "referenceTiers" not in doc:
            doc["referenceTiers"] = [item["tier"] for item in doc["readouts"]]
        tiers = doc["referenceTiers"]
        if len(tiers) != 6 or any(tier not in TIERS for tier in tiers):
            raise ValueError("bad UR template reference radar tiers")
        return doc
    except (KeyError, TypeError, AttributeError, IndexError, RecursionError, ValueError) as exc:
        raise ValueError(f"invalid ur-layout.json: {exc}") from exc
