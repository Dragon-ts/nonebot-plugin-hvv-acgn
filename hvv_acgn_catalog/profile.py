"""Optional card-face data; independent of the bot and Pillow."""
from __future__ import annotations

import json
import math
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

TIERS = ("N", "R", "SR", "SSR", "UR")
_SCORE_BANDS = ((1, 39), (20, 59), (40, 79), (60, 94), (80, 100))
_RECORD_AXES = ["战力", "智力", "魅力", "羁绊", "幸运"]
_UINT32 = 0xFFFFFFFF


class ProfileFormatError(ValueError):
    """The optional authored card records could not be read."""


@dataclass(frozen=True, slots=True)
class RadarValue:
    score: int
    tier: str = "N"


@dataclass(frozen=True, slots=True)
class Talent:
    name: str
    tier: str


@dataclass(frozen=True, slots=True)
class CardProfile:
    rank: int | None = None
    work_rank: int | None = None
    work_count: int | None = None
    year: int | None = None
    media: str = ""
    gender: str = ""
    score: int | None = None
    wish: str = ""
    radar: tuple[RadarValue, ...] = ()
    talents: tuple[Talent, ...] = ()
    summary: str = ""


@dataclass(frozen=True, slots=True)
class WorkInfo:
    size: int
    year: int | None
    media: str


@dataclass(frozen=True, slots=True)
class AuthoredRecord:
    axes: tuple[int, ...]
    talents: tuple[str, ...]
    wish: str

    def encode(self) -> str:
        return json.dumps((self.axes, self.talents, self.wish), ensure_ascii=False, separators=(",", ":"))

    @classmethod
    def decode(cls, payload: str) -> AuthoredRecord:
        axes, names, wish = json.loads(payload)
        return cls(_axes(axes), tuple(_text(name, 80) for name in names[:12]), _text(wish, 400))


Records = dict[int, AuthoredRecord]


def _text(value: object, cap: int) -> str:
    if not isinstance(value, str):
        return ""
    # Ignore malformed optional labels instead of letting them invalidate playable cards.
    return " ".join(value[:cap].encode("utf-8", errors="replace").decode().split())


def _axes(value: object) -> tuple[int, ...]:
    if not isinstance(value, list) or len(value) != 5 or any(
        type(n) is not int or not 0 <= n <= 255 for n in value
    ):
        raise ProfileFormatError("sr.json contains invalid radar values")
    return tuple(value)


def load_records(path: Path) -> Records:
    try:
        with path.open(encoding="utf-8-sig") as file:
            doc = json.load(file)
    except (OSError, ValueError, RecursionError) as exc:
        raise ProfileFormatError(f"could not read optional card records: {path}") from exc
    if not isinstance(doc, dict) or doc.get("attributes") != _RECORD_AXES:
        raise ProfileFormatError("sr.json must list the original five attributes in order")
    talents, cards = doc.get("talents"), doc.get("cards")
    if not isinstance(talents, list) or not isinstance(cards, dict):
        raise ProfileFormatError("sr.json is missing its talents or cards")
    names = [_text(value, 80) for value in talents]
    result: Records = {}
    for key, row in cards.items():
        if not key.isascii() or not key.isdecimal() or len(key) > 19 or not isinstance(row, list) or len(row) < 3:
            raise ProfileFormatError("sr.json contains an invalid card record")
        indices = row[1]
        if not isinstance(indices, list) or any(type(i) is not int or not 0 <= i < len(names) for i in indices):
            raise ProfileFormatError("sr.json contains an invalid talent index")
        result[int(key)] = AuthoredRecord(_axes(row[0]), tuple(names[i] for i in indices[:12] if names[i]), _text(row[2], 400))
    return result


def work_information(doc: dict) -> tuple[WorkInfo, ...]:
    # Called only after the base card/works arrays have been validated.
    sizes = Counter(doc["cards"]["work"])
    media = doc.get("media")
    media = media if isinstance(media, dict) else {}
    info = []
    for index, row in enumerate(doc["works"]):
        code = row[2] if len(row) > 2 and type(row[2]) is int else 0
        year = row[3] if len(row) > 3 and type(row[3]) is int and 0 < row[3] <= 9999 else None
        info.append(WorkInfo(sizes[index], year, _text(media.get(str(code)), 30)))
    return tuple(info)


def work_positions(doc: dict) -> Iterator[tuple[int, int, str]]:
    """Yield work index, 1-based position in that work, and display gender in popularity order."""
    cards = doc["cards"]
    genders = cards.get("gender")
    if not isinstance(genders, list) or len(genders) != len(cards["work"]):
        genders = None
    seen: Counter[int] = Counter()
    for i, work in enumerate(cards["work"]):
        seen[work] += 1
        gender = genders[i] if genders is not None else ""
        yield work, seen[work], "女" if gender == "F" else "男" if gender == "M" else ""


def _ordinary_axes(card_id: int) -> Iterator[int]:
    """Stable 0–98 display values using the pool's documented 32-bit Mulberry stream."""
    state = ((((card_id & _UINT32) ^ 0x9E3779B9) * 0x85EBCA6B) ^ (0x5EED * 0xC2B2AE35) ^ (card_id >> 32)) & _UINT32
    for _ in range(5):
        state = (state + 0x6D2B79F5) & _UINT32
        word = ((state ^ (state >> 15)) * (state | 1)) & _UINT32
        word ^= (word + (word ^ (word >> 7)) * (word | 61)) & _UINT32
        yield ((word ^ (word >> 14)) * 99) >> 32


def _radar_order(card_id: int, rank: int, size: int, authored: AuthoredRecord | None) -> tuple[int, ...]:
    fame = math.floor(100 * (1 - (math.log(rank) / math.log(max(2, size))) ** 2) + .5)
    if authored is None:
        power, intellect, bonds, charm, luck = _ordinary_axes(card_id)
    else:
        power, intellect, charm, bonds, luck = authored.axes
    return power, intellect, bonds, fame, luck, charm


def attribute_sums(ids: list[int], records: Records) -> list[int]:
    return [sum(_radar_order(card_id, pos, len(ids), records.get(card_id))) for pos, card_id in enumerate(ids, 1)]


def banded_scores(tiers: list[int], totals: list[int]) -> list[int]:
    # Each tier ranks the six-stat sums. Ties get the same midpoint percentile.
    histograms: list[Counter[int]] = [Counter() for _ in TIERS]
    for tier, total in zip(tiers, totals):
        histograms[tier][total] += 1
    scores: list[dict[int, int]] = []
    for (lo, hi), counts in zip(_SCORE_BANDS, histograms):
        size = sum(counts.values())
        values: dict[int, int] = {}
        placed = 0
        for total, tied in sorted(counts.items()):
            midpoint = (2 * placed + tied - 1) / (2 * (size - 1)) if size > 1 else 1
            values[total] = math.floor(lo + midpoint * (hi - lo) + .5)
            placed += tied
        scores.append(values)
    return [scores[tier][total] for tier, total in zip(tiers, totals)]


def build_profile(
    card_id: int, tier: str, rank: int, size: int, work_rank: int, work: WorkInfo,
    gender: str, score: int | None, record: AuthoredRecord | None,
) -> CardProfile:
    radar = ()
    if score is not None:
        radar = tuple(
            RadarValue(value, TIERS[max(0, min(4, (value - 79) // 20))])
            for value in _radar_order(card_id, rank, size, record)
        )
    grade = TIERS.index(tier)
    talents = tuple(Talent(name, TIERS[max(1, grade - bool(index))]) for index, name in enumerate(record.talents)) if record else ()
    return CardProfile(rank, work_rank, work.size, work.year, work.media, gender, score,
                       record.wish if record else "", radar, talents)
