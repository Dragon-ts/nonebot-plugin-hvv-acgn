from __future__ import annotations

import json
from bisect import bisect_right
from collections.abc import Iterator
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path
from random import Random, SystemRandom
from unicodedata import normalize

TIERS = ("N", "R", "SR", "SSR", "UR")
# Level-1 ordinary basic pack odds, in N-to-UR order. No pity in this version.
BASE_ODDS = (51, 30, 14, 4, 1)
_THRESHOLDS = tuple(accumulate(BASE_ODDS))
_RNG = SystemRandom()
_MAX_CARD_ID = 2**63 - 1


class PoolFormatError(ValueError):
    pass


def _key(value: str) -> str:
    return normalize("NFKC", value).strip().casefold()


def _label(value: str) -> str:
    # Escaped surrogates can pass the JSON decoder but fail when sent to QQ.
    try:
        value.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise PoolFormatError("cards.json contains invalid Unicode in a label") from exc
    # Keep labels on one line, and keep CQ-like data literal in OneBot text.
    return " ".join(value.split()).replace("[CQ:", "［CQ:")


def _basic_tier(first_draw: bool, rng: Random) -> int:
    return 0 if first_draw else bisect_right(_THRESHOLDS, rng.randrange(100))


def _query_id(query: str) -> int | None:
    digits = query[1:].strip()
    if len(digits) <= 19 and digits.isdecimal():
        card_id = int(digits)
        if 0 < card_id <= _MAX_CARD_ID:
            return card_id
    return None


@dataclass(frozen=True, slots=True)
class Card:
    id: int
    name: str
    ja: str
    work: str
    tier: str

    @property
    def label(self) -> str:
        return f"[{self.tier}] {self.name} · {self.work}"


class CardPool:
    def __init__(self, cards: list[Card]) -> None:
        self._by_id = {card.id: card for card in cards}
        groups: dict[str, list[Card]] = {tier: [] for tier in TIERS}
        for card in cards:
            groups[card.tier].append(card)
        if not all(groups.values()):
            raise PoolFormatError("cards.json must contain cards in every rarity tier")
        self._by_tier = tuple(tuple(groups[tier]) for tier in TIERS)
        self._search = tuple(
            (card, _key(card.name), _key(card.ja), _key(card.work)) for card in cards
        )

    @classmethod
    def load(cls, path: Path, *, strict_tiers: bool = True) -> CardPool:
        with path.open(encoding="utf-8-sig") as file:
            try:
                return cls.from_document(json.load(file), strict_tiers=strict_tiers)
            except (json.JSONDecodeError, UnicodeError) as exc:
                raise PoolFormatError("cards.json must be valid UTF-8 JSON") from exc

    @classmethod
    def from_document(cls, doc: object, *, strict_tiers: bool = True) -> CardPool:
        if not isinstance(doc, dict) or doc.get("tiers") != list(TIERS):
            raise PoolFormatError("cards.json must list the N, R, SR, SSR and UR tiers")
        rows = doc.get("cards")
        works = doc.get("works")
        if not isinstance(rows, dict) or not isinstance(works, list) or not works:
            raise PoolFormatError("cards.json is missing its cards or works")
        columns = [rows.get(key) for key in ("id", "tier", "name", "ja", "work")]
        if any(not isinstance(col, list) for col in columns):
            raise PoolFormatError("cards.json must use the original column format")
        ids, tiers, names, japanese, indices = columns
        if any(len(col) != len(ids) for col in columns) or not ids:
            raise PoolFormatError("cards.json columns must have the same nonzero length")
        if any(type(tier) is not int or not 0 <= tier < len(TIERS) for tier in tiers):
            raise PoolFormatError("cards.json contains an invalid tier")
        titles = []
        for work in works:
            if not isinstance(work, list) or len(work) < 2 or not isinstance(work[1], str):
                raise PoolFormatError("cards.json contains an invalid work")
            titles.append(_label(work[1]))
        if strict_tiers:
            # Input row order is popularity rank; only membership, not odds, changes.
            counts = [tiers.count(tier) for tier in range(len(TIERS))]
            tiers = [tier for tier in reversed(range(len(TIERS))) for _ in range(counts[tier])]
        cards = []
        seen: set[int] = set()
        for card_id, tier, name, ja, work_idx in zip(ids, tiers, names, japanese, indices):
            if type(card_id) is not int or not 0 < card_id <= _MAX_CARD_ID or card_id in seen:
                raise PoolFormatError("cards.json contains an invalid or duplicate card ID")
            if type(work_idx) is not int or not 0 <= work_idx < len(titles):
                raise PoolFormatError("cards.json contains an invalid work index")
            if not isinstance(name, str) or not isinstance(ja, str):
                raise PoolFormatError("cards.json contains an invalid card name")
            seen.add(card_id)
            cards.append(Card(card_id, _label(name) or _label(ja) or f"#{card_id}",
                              _label(ja), titles[work_idx], TIERS[tier]))
        return cls(cards)

    def __len__(self) -> int:
        return len(self._by_id)

    def __iter__(self) -> Iterator[Card]:
        # Insertion order is the source popularity order.
        return iter(self._by_id.values())

    def get(self, card_id: int) -> Card | None:
        return self._by_id.get(card_id)

    def draw_basic(self, first_draw: bool = False, *, rng: Random = _RNG) -> tuple[Card, ...]:
        tier = _basic_tier(first_draw, rng)
        return (rng.choice(self._by_tier[tier]),)

    def find(self, query: str, limit: int = 5) -> tuple[Card, ...]:
        query = _key(query)
        if not query or limit < 1:
            return ()
        if query.startswith("#"):
            card_id = _query_id(query)
            card = self.get(card_id) if card_id is not None else None
            return (card,) if card else ()
        exact: list[Card] = []
        partial: list[Card] = []
        for card, name, ja, work in self._search:
            if query in (name, ja):
                exact.append(card)
                if len(exact) == limit:
                    return tuple(exact)
            elif len(partial) < limit and (query in name or query in ja or query in work):
                partial.append(card)
        return tuple(exact + partial)[:limit]
